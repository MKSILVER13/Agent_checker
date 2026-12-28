from __future__ import annotations

import asyncio
import audioop
import base64
import json
import logging
import os
import re
from pathlib import Path
from urllib.parse import parse_qs
from xml.sax.saxutils import escape

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse, Response
from google import genai
from google.genai import types
from twilio.request_validator import RequestValidator

from live.store import LiveFormStore
from live.validator import FormValidator, LiveCallState


ROOT = Path(__file__).resolve().parents[1]
FORMS_DIR = Path(os.getenv("FORM_DATA_DIR", str(ROOT / "data" / "live_forms")))
TRACES_DIR = Path(os.getenv("LIVE_TRACE_DIR", str(ROOT / "reports" / "live_traces")))
MODEL = os.getenv("GEMINI_LIVE_MODEL", "gemini-2.5-flash-native-audio-preview-12-2025")
PHONE_DIGITS = int(os.getenv("PHONE_DIGITS", "11"))
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

app = FastAPI(title="Live Form-Filling Voice Agent")
logger = logging.getLogger("live.twilio_webhook")
logger.setLevel(logging.INFO)
if not logger.handlers:
    diagnostic_handler = logging.StreamHandler()
    diagnostic_handler.setLevel(logging.INFO)
    diagnostic_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(diagnostic_handler)
logger.propagate = False

TOOL_DECLARATION = {
    "name": "save_confirmed_field",
    "description": (
        "Submit one field after reading the value back to the caller and hearing confirmation. "
        "The server validates the value, writes it to the local JSON form, and reads it back. "
        "If success is 0, say say_to_caller and do not claim the field was saved."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "field_name": {
                "type": "STRING",
                "enum": ["name", "phone", "email", "appointment_preference"],
            },
            "value": {"type": "STRING"},
            "caller_confirmed": {"type": "BOOLEAN"},
        },
        "required": ["field_name", "value", "caller_confirmed"],
    },
}

COMPLETION_TOOL_DECLARATION = {
    "name": "check_form_complete",
    "description": "Read the saved JSON form and verify that all four required fields are present and valid before telling the caller the form is complete.",
    "parameters": {"type": "OBJECT", "properties": {}, "required": []},
}

SYSTEM_INSTRUCTION = """You are a friendly, concise voice assistant completing a four-field form.
Collect full name, phone number, email address, and appointment preference, one at a time.
Repeat the name, phone number, and email back clearly and ask whether you heard them correctly.
Do not call save_confirmed_field until the caller confirms that field.
After the tool returns success 1, continue to the next field. After all four fields have
successfully saved, call check_form_complete and say the form is complete only if it
returns complete true. If success is 0, do not say
the value was saved. Speak the exact say_to_caller guidance from the tool result, then let
the caller correct or repeat the field. If the tool says handoff is true, explain that the
form is incomplete and a person needs to help. Never invent a value or claim a save that
the tool did not verify."""


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "model": MODEL, "phone_digits": str(PHONE_DIGITS)}


@app.post("/voice")
async def voice_webhook(request: Request) -> Response:
    if not PUBLIC_BASE_URL:
        return PlainTextResponse("PUBLIC_BASE_URL is not configured", status_code=500)
    body = (await request.body()).decode("utf-8", errors="replace")
    params = {key: values[-1] for key, values in parse_qs(body, keep_blank_values=True).items()}
    public_url = f"{PUBLIC_BASE_URL}{request.url.path}"
    signature_header_name = next(
        (
            name
            for name in ("x-twilio-signature", "http_x_twilio_signature")
            if request.headers.get(name)
        ),
        "",
    )
    signature = request.headers.get(signature_header_name, "")
    signature_valid = _valid_twilio_signature(public_url, params, signature)
    logger.info(
        "Twilio /voice validation: path=%s public_url=%s signature_header_name=%s signature_present=%s signature_valid=%s",
        request.url.path,
        public_url,
        signature_header_name or "none",
        bool(signature),
        signature_valid,
    )
    if not signature_valid:
        return PlainTextResponse("Invalid Twilio signature", status_code=403)

    ws_url = "wss://" + PUBLIC_BASE_URL.removeprefix("https://").removeprefix("http://") + "/media-stream"
    twiml = f"<?xml version=\"1.0\" encoding=\"UTF-8\"?><Response><Connect><Stream url=\"{escape(ws_url)}\"/></Connect></Response>"
    return Response(content=twiml, media_type="application/xml")


@app.websocket("/media-stream")
async def media_stream(websocket: WebSocket) -> None:
    if not GEMINI_API_KEY:
        await websocket.close(code=1011, reason="GEMINI_API_KEY is not configured")
        return
    if not PUBLIC_BASE_URL:
        await websocket.close(code=1011, reason="PUBLIC_BASE_URL is not configured")
        return
    public_ws_url = "wss://" + PUBLIC_BASE_URL.removeprefix("https://").removeprefix("http://") + "/media-stream"
    signature = websocket.headers.get("x-twilio-signature", "")
    if not _valid_twilio_signature(public_ws_url, {}, signature):
        await websocket.close(code=1008, reason="Invalid Twilio signature")
        return

    await websocket.accept()
    stream_sid = ""
    call_sid = "unknown-call"
    try:
        # Twilio first sends connected/start messages. Wait for start to obtain stable IDs.
        while True:
            message = json.loads(await websocket.receive_text())
            if message.get("event") == "start":
                stream_sid = message["start"]["streamSid"]
                call_sid = _safe_call_sid(message["start"].get("callSid", "unknown-call"))
                break
            if message.get("event") == "stop":
                return

        state = LiveCallState(
            call_sid=call_sid,
            record_path=FORMS_DIR / f"{call_sid}.json",
            trace_path=TRACES_DIR / f"{call_sid}.jsonl",
            phone_digits=PHONE_DIGITS,
        )
        validator = FormValidator(phone_digits=PHONE_DIGITS)
        form_store = LiveFormStore(state, validator)
        form_store.log("call_started", stream_sid=stream_sid, model=MODEL)

        client = genai.Client(api_key=GEMINI_API_KEY, http_options={"api_version": "v1beta"})
        config = {
            "response_modalities": ["AUDIO"],
            "input_audio_transcription": {},
            "output_audio_transcription": {},
            "system_instruction": SYSTEM_INSTRUCTION,
            "tools": [{"function_declarations": [TOOL_DECLARATION, COMPLETION_TOOL_DECLARATION]}],
        }
        async with client.aio.live.connect(model=MODEL, config=config) as session:
            await session.send_client_content(
                turns={"parts": [{"text": "Greet the caller and begin by asking for their full name."}]}
            )
            await _bridge_call(websocket, session, stream_sid, form_store)
        form_store.log("call_ended")
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        # Keep the detailed exception in the server console, not in the caller-facing response.
        print(f"Live call {call_sid} failed: {type(exc).__name__}: {exc}")
        try:
            await websocket.close(code=1011, reason="Voice session ended unexpectedly")
        except Exception:
            pass


async def _bridge_call(websocket: WebSocket, session, stream_sid: str, form_store: LiveFormStore) -> None:
    input_rate_state = None
    output_rate_state = None

    async def phone_to_gemini() -> None:
        nonlocal input_rate_state
        while True:
            message = json.loads(await websocket.receive_text())
            event = message.get("event")
            if event == "media":
                ulaw_8k = base64.b64decode(message["media"]["payload"])
                pcm_8k = audioop.ulaw2lin(ulaw_8k, 2)
                pcm_16k, input_rate_state = audioop.ratecv(pcm_8k, 2, 1, 8000, 16000, input_rate_state)
                await session.send_realtime_input(
                    audio=types.Blob(data=pcm_16k, mime_type="audio/pcm;rate=16000")
                )
            elif event == "stop":
                form_store.log("phone_stream_stopped")
                return

    async def gemini_to_phone() -> None:
        nonlocal output_rate_state
        async for response in session.receive():
            server_content = getattr(response, "server_content", None)
            if server_content:
                for side in ("input_transcription", "output_transcription"):
                    transcription = getattr(server_content, side, None)
                    text = getattr(transcription, "text", "") if transcription else ""
                    if text:
                        form_store.log("transcription", side=side, text=text)
            if response.data is not None:
                pcm_24k = response.data
                pcm_8k, output_rate_state = audioop.ratecv(pcm_24k, 2, 1, 24000, 8000, output_rate_state)
                ulaw_8k = audioop.lin2ulaw(pcm_8k, 2)
                await websocket.send_json(
                    {
                        "event": "media",
                        "streamSid": stream_sid,
                        "media": {"payload": base64.b64encode(ulaw_8k).decode("ascii")},
                    }
                )

            if server_content and server_content.interrupted:
                await websocket.send_json({"event": "clear", "streamSid": stream_sid})

            if response.tool_call:
                function_responses = []
                for call in response.tool_call.function_calls:
                    if call.name == "save_confirmed_field":
                        args = call.args or {}
                        result = form_store.save_confirmed_field(
                            field_name=str(args.get("field_name", "")),
                            value=str(args.get("value", "")),
                            caller_confirmed=bool(args.get("caller_confirmed", False)),
                        )
                    elif call.name == "check_form_complete":
                        result = form_store.check_form_complete()
                    else:
                        result = {"success": 0, "reason": "unknown_tool", "say_to_caller": "I could not process that form action. Let me try again."}
                    form_store.log("validator_tool_result", tool=call.name, result=result)
                    function_responses.append(
                        types.FunctionResponse(id=call.id, name=call.name, response=result)
                    )
                await session.send_tool_response(function_responses=function_responses)

    tasks = [asyncio.create_task(phone_to_gemini()), asyncio.create_task(gemini_to_phone())]
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    for task in done:
        exception = task.exception()
        if exception:
            raise exception


def _valid_twilio_signature(url: str, params: dict[str, str], signature: str) -> bool:
    if not TWILIO_AUTH_TOKEN or not signature:
        return False
    return RequestValidator(TWILIO_AUTH_TOKEN).validate(url, params, signature)


def _safe_call_sid(value: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_-]", "", value)
    return clean or "unknown-call"
