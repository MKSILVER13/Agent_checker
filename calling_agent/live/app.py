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

from live.agents.date_options import LocalDateOptionAgent
from live.agents.form_schema import DummyFormSchemaAgent
from live.store import LiveFormStore
from live.validator import FormValidator, LiveCallState
from live.workflow import FormWorkflow


ROOT = Path(__file__).resolve().parents[1]


def _project_path(variable: str, default: Path) -> Path:
    configured = Path(os.getenv(variable, str(default))).expanduser()
    if not configured.is_absolute():
        configured = ROOT / configured
    return configured.resolve()


FORMS_DIR = _project_path("FORM_DATA_DIR", ROOT / "data" / "live_forms")
TRACES_DIR = _project_path("LIVE_TRACE_DIR", ROOT / "reports" / "live_traces")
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

FIELD_SCHEMA = DummyFormSchemaAgent().get_form_schema()
FIELD_NAMES = [field["name"] for field in FIELD_SCHEMA]

SAVE_TOOL_DECLARATION = {
    "name": "save_confirmed_field",
    "description": (
        "Submit one field after reading the value back to the caller and hearing confirmation. "
        "The server validates the value, writes it to the local JSON form, and reads it back. "
        "If success is 0, say say_to_caller and do not claim the field was saved."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "field_name": {"type": "STRING", "enum": FIELD_NAMES},
            "value": {"type": "STRING"},
            "caller_confirmed": {"type": "BOOLEAN"},
        },
        "required": ["field_name", "value", "caller_confirmed"],
    },
}
GET_NEXT_FIELD_TOOL_DECLARATION = {
    "name": "get_next_form_field",
    "description": "Get the deterministic next unfinished field, respecting the caller's deferred-field queue.",
    "parameters": {"type": "OBJECT", "properties": {}, "required": []},
}
DEFER_FIELD_TOOL_DECLARATION = {
    "name": "defer_form_field",
    "description": "Defer an unfinished field until the end when the caller asks to skip it for now.",
    "parameters": {
        "type": "OBJECT",
        "properties": {"field_name": {"type": "STRING", "enum": FIELD_NAMES}},
        "required": ["field_name"],
    },
}
SELECT_FIELD_TOOL_DECLARATION = {
    "name": "select_form_field",
    "description": "Select an unfinished/deferred field after the caller chooses which one to fill next.",
    "parameters": {
        "type": "OBJECT",
        "properties": {"field_name": {"type": "STRING", "enum": FIELD_NAMES}},
        "required": ["field_name"],
    },
}
OFFER_DATES_TOOL_DECLARATION = {
    "name": "offer_appointment_dates",
    "description": "Get exactly three new future weekday date suggestions. Repeated calls never return dates already offered in this call.",
    "parameters": {"type": "OBJECT", "properties": {}, "required": []},
}
COMPLETION_TOOL_DECLARATION = {
    "name": "check_form_complete",
    "description": "Read the saved JSON form and verify every required field from the form schema before claiming completion.",
    "parameters": {"type": "OBJECT", "properties": {}, "required": []},
}


def _build_system_instruction(fields: list[dict[str, str]]) -> str:
    field_list = ", ".join(f"{field['name']} ({field['label']})" for field in fields)
    return f"""You are a friendly, concise caller-facing voice gatherer completing a form.
The deterministic form-schema agent supplied these required fields in order: {field_list}.
Ask one field at a time and use get_next_form_field to follow the workflow's active/deferred order.
Repeat back name, phone, and email clearly. Do not save any value until the caller confirms it.

If the caller asks to skip a field, call defer_form_field for that field. If its result has
must_choose_now true, tell the caller all unfinished fields are deferred and ask which field
they want to fill now; then call select_form_field with their choice. Do not silently skip a
field or let the form be reported complete while any required field remains unfinished.

For appointment_preference, call offer_appointment_dates and offer exactly those three dates.
If the caller rejects all three, call the tool again for three different dates; never repeat a
date already offered during this call. If the caller proposes a specific date, repeat and
confirm it as a preference, but do not claim it is available or booked. These are suggestions,
not live calendar availability.

If the caller gives an unclear answer, ask a short clarification. Accept corrections and
revalidate/resave the corrected field. On successful save, use get_next_form_field to continue.
After all fields are verified, call check_form_complete and claim completion only if it returns
complete true. On save failure or mismatch, follow the tool's say_to_caller guidance. If the
tool says handoff is true, explain that the form is incomplete and offer a person to help.
Never invent a value, date, availability, or successful save."""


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
        schema_agent = DummyFormSchemaAgent()
        field_schema = schema_agent.get_form_schema()
        form_store = LiveFormStore(
            state,
            FormValidator(phone_digits=PHONE_DIGITS),
            required_fields=[field["name"] for field in field_schema],
        )
        workflow = FormWorkflow(field_schema)
        date_agent = LocalDateOptionAgent()
        form_store.log(
            "call_started",
            provider="vonage",
            model=MODEL,
            form_schema_agent="dummy_deterministic",
            fields=field_schema,
        )
        logger.info("Vonage media WebSocket connected")

        client = genai.Client(api_key=GEMINI_API_KEY, http_options={"api_version": "v1beta"})
        config = {
            "response_modalities": ["AUDIO"],
            "input_audio_transcription": {},
            "output_audio_transcription": {},
            "system_instruction": _build_system_instruction(field_schema),
            "tools": [{"function_declarations": [
                SAVE_TOOL_DECLARATION,
                GET_NEXT_FIELD_TOOL_DECLARATION,
                DEFER_FIELD_TOOL_DECLARATION,
                SELECT_FIELD_TOOL_DECLARATION,
                OFFER_DATES_TOOL_DECLARATION,
                COMPLETION_TOOL_DECLARATION,
            ]}],
        }
        first_field = workflow.get_next_field()["field"]
        async with client.aio.live.connect(model=MODEL, config=config) as session:
            await session.send_client_content(
                turns={"parts": [{"text": f"Greet the caller and begin by asking for the {first_field['label']}."}]}
            )
            await _bridge_call(websocket, session, form_store, workflow, date_agent)
        form_store.log("call_ended")
    except WebSocketDisconnect:
        logger.info("Vonage media WebSocket disconnected")
    except Exception as exc:
        logger.exception("Vonage live session failed (%s)", type(exc).__name__)
        try:
            await websocket.close(code=1011, reason="Voice session ended unexpectedly")
        except Exception:
            pass


async def _bridge_call(
    websocket: WebSocket,
    session,
    form_store: LiveFormStore,
    workflow: FormWorkflow,
    date_agent: LocalDateOptionAgent,
) -> None:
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
                                caller_confirmed=args.get("caller_confirmed") is True,
                            )
                            if result.get("success") == 1:
                                next_progress = workflow.mark_completed(str(args.get("field_name", "")))
                                result["next_field"] = next_progress["field"]
                                result["deferred_fields"] = next_progress["deferred_fields"]
                        elif call.name == "get_next_form_field":
                            result = workflow.get_next_field()
                        elif call.name == "defer_form_field":
                            args = call.args or {}
                            result = workflow.defer_field(str(args.get("field_name", "")))
                            form_store.log("field_deferred", **result)
                        elif call.name == "select_form_field":
                            args = call.args or {}
                            result = workflow.select_field_to_fill(str(args.get("field_name", "")))
                            form_store.log("field_selected", **result)
                        elif call.name == "offer_appointment_dates":
                            result = workflow.offer_dates(date_agent)
                            form_store.log("appointment_dates_offered", **result)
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
