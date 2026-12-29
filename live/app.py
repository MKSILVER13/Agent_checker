from __future__ import annotations

import asyncio
import audioop
import json
import logging
import os
import re
import secrets
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, PlainTextResponse
from google import genai
from google.genai import types

from live.store import LiveFormStore
from live.validator import FormValidator, LiveCallState


ROOT = Path(__file__).resolve().parents[1]
FORMS_DIR = Path(os.getenv("FORM_DATA_DIR", str(ROOT / "data" / "live_forms")))
TRACES_DIR = Path(os.getenv("LIVE_TRACE_DIR", str(ROOT / "reports" / "live_traces")))
MODEL = os.getenv("GEMINI_LIVE_MODEL", "gemini-2.5-flash-native-audio-preview-12-2025")
PHONE_DIGITS = int(os.getenv("PHONE_DIGITS", "11"))
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
VONAGE_WEBHOOK_TOKEN = os.getenv("VONAGE_WEBHOOK_TOKEN", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

app = FastAPI(title="Live Form-Filling Voice Agent (Vonage)")
logger = logging.getLogger("live.vonage_voice")
logger.setLevel(logging.INFO)
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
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
            "field_name": {"type": "STRING", "enum": ["name", "phone", "email", "appointment_preference"]},
            "value": {"type": "STRING"},
            "caller_confirmed": {"type": "BOOLEAN"},
        },
        "required": ["field_name", "value", "caller_confirmed"],
    },
}
COMPLETION_TOOL_DECLARATION = {
    "name": "check_form_complete",
    "description": "Read the saved JSON form and verify all four required fields before claiming completion.",
    "parameters": {"type": "OBJECT", "properties": {}, "required": []},
}
SYSTEM_INSTRUCTION = """You are a friendly, concise voice assistant completing a four-field form.
Collect full name, phone number, email address, and appointment preference, one at a time.
Repeat the name, phone number, and email back clearly and ask whether you heard them correctly.
Do not call save_confirmed_field until the caller confirms that field. After all fields save,
call check_form_complete and say the form is complete only if it returns complete true. If a
save fails, follow say_to_caller from the tool result and let the caller correct or repeat it.
If the tool says handoff is true, explain that the form is incomplete and a person needs to
help. Never invent a value or claim a save that the tool did not verify."""


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "provider": "vonage", "model": MODEL, "phone_digits": str(PHONE_DIGITS)}


@app.api_route("/voice", methods=["GET", "POST"])
async def voice_answer(request: Request):
    """Vonage answer webhook: return the NCCO that connects the call to our audio socket."""
    if not PUBLIC_BASE_URL or not VONAGE_WEBHOOK_TOKEN:
        return PlainTextResponse("PUBLIC_BASE_URL or VONAGE_WEBHOOK_TOKEN is not configured", status_code=500)
    if not secrets.compare_digest(request.query_params.get("token", ""), VONAGE_WEBHOOK_TOKEN):
        logger.warning("Rejected Vonage answer webhook: missing/invalid URL token")
        return PlainTextResponse("Forbidden", status_code=403)

    ws_url = "wss://" + PUBLIC_BASE_URL.removeprefix("https://").removeprefix("http://") + "/media-stream"
    ncco = [{
        "action": "connect",
        "endpoint": [{
            "type": "websocket",
            "uri": ws_url,
            "content-type": "audio/l16;rate=16000",
            "authorization": {"type": "custom", "value": f"Bearer {VONAGE_WEBHOOK_TOKEN}"},
        }],
    }]
    logger.info("Returned Vonage NCCO connect action for %s", ws_url)
    return JSONResponse(ncco)


@app.websocket("/media-stream")
async def media_stream(websocket: WebSocket) -> None:
    authorization = websocket.headers.get("authorization", "")
    expected = f"Bearer {VONAGE_WEBHOOK_TOKEN}"
    if not VONAGE_WEBHOOK_TOKEN or not secrets.compare_digest(authorization, expected):
        logger.warning("Rejected Vonage audio WebSocket: auth_present=%s", bool(authorization))
        await websocket.close(code=1008, reason="Invalid Vonage connection authorization")
        return
    if not GEMINI_API_KEY:
        await websocket.close(code=1011, reason="GEMINI_API_KEY is not configured")
        return

    await websocket.accept()
    call_id = uuid.uuid4().hex
    try:
        state = LiveCallState(
            call_sid=call_id,
            record_path=FORMS_DIR / f"{call_id}.json",
            trace_path=TRACES_DIR / f"{call_id}.jsonl",
            phone_digits=PHONE_DIGITS,
        )
        form_store = LiveFormStore(state, FormValidator(phone_digits=PHONE_DIGITS))
        form_store.log("call_started", provider="vonage", model=MODEL)
        logger.info("Vonage media WebSocket connected")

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
            await _bridge_call(websocket, session, form_store)
        form_store.log("call_ended")
    except WebSocketDisconnect:
        logger.info("Vonage media WebSocket disconnected")
    except Exception as exc:
        logger.exception("Vonage live session failed (%s)", type(exc).__name__)
        try:
            await websocket.close(code=1011, reason="Voice session ended unexpectedly")
        except Exception:
            pass


async def _bridge_call(websocket: WebSocket, session, form_store: LiveFormStore) -> None:
    output_rate_state = None

    def make_audio_stats() -> dict[str, float | int | None]:
        return {
            "window_started": time.monotonic(),
            "last_packet": None,
            "packets": 0,
            "bytes": 0,
            "max_gap_ms": 0.0,
            "max_forward_ms": 0.0,
            "peak_rms": 0,
            "rms_total": 0,
        }

    def log_audio_window(direction: str, stats: dict[str, float | int | None], force: bool = False) -> None:
        now = time.monotonic()
        started = float(stats["window_started"])
        packets = int(stats["packets"])
        if packets and (force or now - started >= 1.0):
            form_store.log(
                "audio_transport_window",
                direction=direction,
                window_ms=round((now - started) * 1000),
                packets=packets,
                bytes=int(stats["bytes"]),
                max_packet_gap_ms=round(float(stats["max_gap_ms"]), 1),
                max_forward_ms=round(float(stats["max_forward_ms"]), 1),
                peak_rms=int(stats["peak_rms"]),
                mean_packet_rms=round(int(stats["rms_total"]) / packets),
            )
            stats.update(make_audio_stats())

    async def phone_to_gemini() -> None:
        stats = make_audio_stats()
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                log_audio_window("phone_to_gemini", stats, force=True)
                form_store.log("phone_stream_stopped")
                return
            if message.get("bytes"):
                now = time.monotonic()
                previous = stats["last_packet"]
                if previous is not None:
                    stats["max_gap_ms"] = max(float(stats["max_gap_ms"]), (now - float(previous)) * 1000)
                pcm = message["bytes"]
                packet_rms = audioop.rms(pcm[: len(pcm) // 2 * 2], 2) if len(pcm) >= 2 else 0
                stats["last_packet"] = now
                stats["packets"] = int(stats["packets"]) + 1
                stats["bytes"] = int(stats["bytes"]) + len(pcm)
                stats["peak_rms"] = max(int(stats["peak_rms"]), packet_rms)
                stats["rms_total"] = int(stats["rms_total"]) + packet_rms
                forward_started = time.monotonic()
                await session.send_realtime_input(
                    audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000")
                )
                stats["max_forward_ms"] = max(
                    float(stats["max_forward_ms"]), (time.monotonic() - forward_started) * 1000
                )
                log_audio_window("phone_to_gemini", stats)
            elif message.get("text"):
                try:
                    event = json.loads(message["text"])
                except json.JSONDecodeError:
                    logger.warning("Ignored malformed Vonage WebSocket text event")
                    continue
                event_name = event.get("event", "unknown")
                if event_name == "websocket:connected":
                    logger.info("Vonage audio stream ready; content_type=%s", event.get("content-type", "unknown"))
                elif event_name in {"websocket:cleared", "websocket:notify"}:
                    form_store.log("vonage_control_event", event=event_name)
                else:
                    form_store.log("vonage_control_event", event=event_name)

    async def gemini_to_phone() -> None:
        nonlocal output_rate_state
        stats = make_audio_stats()
        last_input_transcription_at = None
        turn_number = 0
        while True:
            turn_number += 1
            first_audio_chunk = True
            # The Live SDK receive iterator ends after a model turn. Start another iterator
            # so caller audio can trigger later turns instead of closing the phone stream.
            async for response in session.receive():
                server_content = getattr(response, "server_content", None)
                if server_content:
                    for side in ("input_transcription", "output_transcription"):
                        transcription = getattr(server_content, side, None)
                        text = getattr(transcription, "text", "") if transcription else ""
                        if text:
                            form_store.log("transcription", side=side, text=text)
                            if side == "input_transcription":
                                last_input_transcription_at = time.monotonic()
                if response.data is not None:
                    # Gemini returns 24 kHz PCM; the Vonage stream is configured for 16 kHz.
                    pcm_16k, output_rate_state = audioop.ratecv(
                        response.data, 2, 1, 24000, 16000, output_rate_state
                    )
                    now = time.monotonic()
                    previous = stats["last_packet"]
                    if previous is not None:
                        stats["max_gap_ms"] = max(float(stats["max_gap_ms"]), (now - float(previous)) * 1000)
                    stats["last_packet"] = now
                    stats["packets"] = int(stats["packets"]) + 1
                    stats["bytes"] = int(stats["bytes"]) + len(pcm_16k)
                    packet_rms = audioop.rms(pcm_16k[: len(pcm_16k) // 2 * 2], 2) if len(pcm_16k) >= 2 else 0
                    stats["peak_rms"] = max(int(stats["peak_rms"]), packet_rms)
                    stats["rms_total"] = int(stats["rms_total"]) + packet_rms
                    if first_audio_chunk:
                        latency_ms = (
                            round((now - last_input_transcription_at) * 1000)
                            if last_input_transcription_at is not None
                            else None
                        )
                        form_store.log(
                            "gemini_audio_first_chunk",
                            turn=turn_number,
                            ms_after_input_transcription=latency_ms,
                        )
                        first_audio_chunk = False
                    send_started = time.monotonic()
                    await websocket.send_bytes(pcm_16k)
                    stats["max_forward_ms"] = max(
                        float(stats["max_forward_ms"]), (time.monotonic() - send_started) * 1000
                    )
                    log_audio_window("gemini_to_vonage", stats)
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
                        function_responses.append(types.FunctionResponse(id=call.id, name=call.name, response=result))
                    await session.send_tool_response(function_responses=function_responses)
            log_audio_window("gemini_to_vonage", stats, force=True)
            form_store.log("gemini_turn_complete")

    tasks = [asyncio.create_task(phone_to_gemini()), asyncio.create_task(gemini_to_phone())]
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    for task in done:
        if task.exception():
            raise task.exception()


def _safe_call_id(value: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_-]", "", value)
    return clean or "vonage-call"
