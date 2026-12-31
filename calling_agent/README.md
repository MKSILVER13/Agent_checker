# Live Form-Filling Voice Agent

A real phone call connected to Gemini Live through Vonage. The assistant collects four fields; local tools validate answers, save JSON, read it back and check completion.

| Item | Implementation |
| --- | --- |
| Voice provider | Vonage Voice API |
| Conversation model | Hosted Gemini Live native-audio model; configurable model ID |
| Server | FastAPI + Uvicorn; public HTTPS/WebSocket tunnel during development |
| Supporting roles | Deterministic Python schema, workflow, date and validation helpers |
| Storage | One local JSON record and JSONL trace per audio session |
| Model training | No local model training, fine-tuning, RL or downloaded LLM |
| Related component | [Active Recall cache](../agent_cache/README.md); independent and not connected to live calls |

## Workflow

<p align="center">
  <a href="voice_form_state_diagram_by_agent.png">
    <img src="voice_form_state_diagram_by_agent.png" alt="Live voice workflow: schema, field collection, deferral, date suggestions, clarification, validation, JSON readback, completion and handoff" width="760">
  </a>
</p>

**Closed-loop verification:** a write response of `1` is not sufficient. The tool must read back the expected value; the final check must find all required values still matching this call's verified values.

| Role | Responsibility | Location |
| --- | --- | --- |
| Gemini gatherer | Speak, understand answers, confirm values, request tools and explain recovery | Hosted model; `live/app.py` orchestration |
| Schema helper | Return name, phone, email and appointment preference in that order | `live/agents/form_schema.py` |
| Workflow helper | Track current/completed/deferred fields and offered dates | `live/workflow.py` |
| Date helper | Return three future weekdays not offered earlier in this session | `live/agents/date_options.py` |
| Validator | Return structured format/missing/unknown-field issues | `live/validator.py` |
| Form store | Enforce confirmation, write/readback, retry limits, verified-value state and completion checks | `live/store.py` |
| Audio bridge | Connect the phone stream, Gemini session and tool dispatcher | `live/app.py` |

The gatherer uses an LLM. Supporting roles are synchronous Python functions during tool handling; the validator is not another LLM or a separately running validation process.

## End-to-end call and audio path

| Step | What happens |
| ---: | --- |
| 1 | `main.py call <number>` signs an RS256 application JWT and sends `POST /v1/calls` |
| 2 | Vonage calls the destination; once answered, it fetches this app's `/voice?token=...` |
| 3 | `/voice` returns an NCCO `connect` instruction with a secure `/media-stream` WebSocket endpoint |
| 4 | The app checks the WebSocket bearer token, creates per-session state and loads the schema |
| 5 | `client.aio.live.connect(model=MODEL, config=config)` opens a persistent bidirectional Gemini Live session |
| 6 | The app sends an initial greeting/first-field instruction and starts two asynchronous forwarding tasks |
| 7 | Caller PCM is forwarded to Gemini; model audio is resampled and forwarded to Vonage |
| 8 | Gemini tool requests execute locally; results return through `session.send_tool_response(...)` |
| 9 | Successful saves advance the workflow; final completion requires a fresh record check |
| 10 | A disconnect/task ending cancels the remaining forwarding task; the session ends |

### Audio and model configuration

| Setting | Value / behavior in this code |
| --- | --- |
| Vonage stream | Mono, 16-bit PCM; NCCO `audio/l16;rate=16000` |
| Input to Gemini | `audio/pcm;rate=16000` via `send_realtime_input` |
| Output from Gemini | 24 kHz PCM, resampled to 16 kHz using `audioop.ratecv` with retained conversion state |
| Transport | Phone ↔ Vonage ↔ public tunnel ↔ FastAPI WebSocket ↔ Gemini Live |
| SDK API version | `v1beta` |
| Response modality | `AUDIO` |
| Transcription | Input and output transcription enabled |
| Tools | Six local function declarations, listed below |
| Turn receive loop | Starts a new `session.receive()` iterator after each model turn; a turn ending does not by itself close the call |
| Sampling controls | Temperature, top-p, top-k and output-token limit are not explicitly set; provider/SDK defaults apply |
| Voice / endpointing | No custom voice name, VAD thresholds or silence timeout configured |
| Prompt | One field at a time; confirm sensitive-to-mishearing values; follow defer/date/validation/recovery tools |

- The sample model ID is `gemini-2.5-flash-native-audio-preview-12-2025`; set `GEMINI_LIVE_MODEL` to a model currently available to your account.
- Gemini's weights, training data, parameter count and provider defaults are not defined or trained by this repository.
- There is no local ASR pipeline or generated conversation dataset. Live transcription is supplied by the Gemini session.

## Form fields and normalization

| Field | Validation | Important limit |
| --- | --- | --- |
| `name` | Non-empty after trimming | One-word/unfamiliar names are accepted; identity is not verified |
| `phone` | Exactly `PHONE_DIGITS` numerical characters after ignoring non-digits; default 11 | Digit-count check, not full international-number validation; formatting is preserved in storage |
| `email` | Simple `local@domain.suffix` format with no whitespace | Does not prove mailbox existence |
| `appointment_preference` | Trimmed text length ≥3 | Free-text preference; not strict date parsing or calendar availability |
| Unknown field | Rejected | Only schema-supported fields may be saved |

- Stored text is stripped at its ends; no extra spelling correction, email conversion or phone-country inference is performed.
- The caller-confirmation flag must be the Boolean `true`; strings such as `"true"` or `"false"` are rejected.
- Gemini supplies that flag. The server cannot independently prove what the caller intended or actually confirmed.

## Tools and conversation behavior

| Tool | Inputs | Effect / main response |
| --- | --- | --- |
| `get_next_form_field` | None | Return current/next unfinished field and deferral information |
| `defer_form_field` | `field_name` | Queue unfinished field for later; return next field or `must_choose_now` |
| `select_form_field` | `field_name` | Select a caller-chosen unfinished field; remove it from the deferred queue |
| `offer_appointment_dates` | None | Return exactly three previously unoffered dates, or exhaustion guidance |
| `save_confirmed_field` | `field_name`, `value`, `caller_confirmed` | Validate, save and verify; return `success: 1/0`, issues and recovery guidance |
| `check_form_complete` | None | Re-read required fields; return Boolean `complete`, `field_issues` and `saved_fields` |

### Skips, corrections and dates

- **Normal order:** name → phone → email → appointment preference.
- **Skip:** the field stays required; unfinished active fields are handled before deferred fields.
- **All unfinished fields deferred:** `defer_form_field` returns `must_choose_now` and the pending choices; the prompt instructs Gemini to ask the caller to choose and call `select_form_field`.
- **Correction:** submit the corrected value with fresh confirmation; previous verification for that field is invalidated until the new save/readback succeeds.
- **Date offer:** scan days 1–365 after the server's current local date; keep weekdays and exclude previously offered ISO dates.
- **Reject all three:** request another batch; offered dates do not repeat within this session.
- **Exhaustion:** fewer than three remaining suggestions returns `date_options_exhausted`; ask for a preference or offer help.
- **Custom preference:** Gemini may confirm caller-proposed free text; the system does not reserve a calendar slot.

### Save and failure policy

| Condition | Tool behavior |
| --- | --- |
| Missing confirmation / invalid candidate | Aggregate detected issues into one response; increment that field's clarification count |
| First two rejected submissions | Return clarification guidance |
| Third rejected submission | Return `handoff: true` and incomplete guidance |
| First storage read/write error during save | Return `retryable: true`; gatherer may repeat the save once |
| Second such error | Return `retryable: false`, `handoff: true`; later save calls for that field are blocked |
| Write reported success, readback differs | Attempt one corrective write and read again within that save request |
| Corrective write fails / mismatch remains | Return failure and handoff guidance |
| Readback unreadable or not a JSON object | Return failure and handoff guidance; never report verified success |
| Required value changes after verification | Final check returns `verified_value_mismatch` |
| Pre-existing valid text never verified in this call | Final check returns `not_verified_in_this_call` |

- Counters are per field and session; successful saves do not reset the stored failure counters.
- Clarification/handoff results guide Gemini; there is no automatic human transfer or hard call termination on handoff.
- A `1` means the field passed this tool's checks and readback. `complete: true` requires every required field to pass format, current-call verification and exact-value comparison again.

### Example tool exchange

Fictional input; this is a tool contract, not a measured call transcript:

```json
{"field_name": "name", "value": "Example Caller", "caller_confirmed": true}
```

Successful result:

```json
{"success": 1, "field": "name", "saved_value": "Example Caller", "verified": true}
```

Final form JSON contains only collected values, for example:

```json
{
  "name": "Example Caller",
  "phone": "01234567890",
  "email": "caller@example.com",
  "appointment_preference": "Next Monday"
}
```

Completion status, failures and transcript events are recorded in the trace; this JSON is not a calendar booking or customer directory.

## Storage, state and observability

| Item | Location / behavior |
| --- | --- |
| Local session ID | Random UUID generated when an audio WebSocket is accepted; trace key is historically named `call_sid` |
| Form record | `data/live_forms/<local-session-id>.json` |
| Trace | `reports/live_traces/<local-session-id>.jsonl`; UTC timestamp, session ID, event and details |
| Write method | Write a temporary `.tmp` file, then replace the JSON record |
| In-memory state | Verified values, clarification/storage counters, active/deferred/completed fields and offered dates |
| Reconnect/new call | New session state; no cross-call identity lookup or restoration |
| Persistence | JSON records and text/event traces; raw PCM audio is forwarded, not saved as a recording |

| Trace evidence | What it reveals |
| --- | --- |
| `save_request`, `save_attempt` | Candidate, confirmation flag, write attempt and `1/0` outcome |
| `validator_reject` | Issue code, evidence and clarification count |
| `readback`, `readback_mismatch`, `readback_failed` | Actual saved value, verification or storage problem |
| `completion_check` | True/false final check and field issues |
| `field_deferred`, `field_selected`, `appointment_dates_offered` | Workflow decisions |
| `transcription` | Model-supplied input/output text |
| `audio_transport_window` | Approximately one-second windows: packets, bytes, maximum arrival gap/forward duration and RMS summaries |
| `gemini_audio_first_chunk`, `gemini_turn_complete` | Observed model-turn timing |

`ms_after_input_transcription` measures local time between an observed input transcript and first output audio chunk. It is not a full phone round-trip or an exact caller-speech-end measurement. Packet gaps can include silence; server timestamps alone do not locate all telephone/network delays.

## Setup

Use **Python 3.11**, starting at the repository root:

```powershell
cd calling_agent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Required resources:

- A Vonage Voice-enabled application, its matching private key and an outbound Voice number.
- A Gemini API key with access to the configured Live audio model.
- A public HTTPS tunnel forwarding to the app's local port.
- An account/destination permitted by the provider; live calls/model use can incur charges.

The Vonage client in this project uses **application ID + private-key JWT**, not account API-key/secret login. Relative key/data/trace paths resolve from `calling_agent/`; `main.py` loads that directory's `.env`.

### Configuration reference

| Variable | Required / default | Purpose |
| --- | --- | --- |
| `GEMINI_API_KEY` | Required for audio session | Gemini authentication |
| `GEMINI_LIVE_MODEL` | Example preview ID above | Native-audio model enabled for your account |
| `VONAGE_APPLICATION_ID` | Required for outbound call | Voice application ID |
| `VONAGE_PRIVATE_KEY_PATH` | Required for outbound call | Matching application private key; e.g. `private.key` |
| `VONAGE_FROM_NUMBER` | Required for outbound call | Configured Vonage number; international digits |
| `VONAGE_API_BASE_URL` | `https://api-ap.vonage.com` | Configured regional Voice API base |
| `PUBLIC_BASE_URL` | Required | Current public HTTPS origin; no `/voice` suffix |
| `VONAGE_WEBHOOK_TOKEN` | Required | Private shared token for answer URL and audio WebSocket |
| `PHONE_DIGITS` | `11` | Required normalized digit count for the collected phone field |
| `FORM_DATA_DIR` | `data/live_forms` | Local JSON directory |
| `LIVE_TRACE_DIR` | `reports/live_traces` | Local JSONL directory |
| `HOST` | `0.0.0.0` | Server bind address |
| `PORT` | `8000` | Local server port; tunnel must target the same port |
| `RELOAD` | `false` | Development auto-reload |

### Start and call

1. Start your tunnel in its own terminal, for example `ngrok http 8000`.
2. Set `PUBLIC_BASE_URL` to the current HTTPS origin in `.env`.
3. Start the app:

```powershell
.\.venv\Scripts\python.exe main.py
```

4. Check the app:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

5. In a second terminal, place an intentional outbound call:

```powershell
.\.venv\Scripts\python.exe main.py call +15551234567
```

Replace the example destination with your permitted number. The client checks a leading `+`, builds a JWT with application ID, issued/expiry times, random token ID and call-path ACL, and uses a 20-second HTTP timeout. JWT expiry is 300 seconds; provider number validation still applies.

From the repository root instead of this directory:

```powershell
.\calling_agent\.venv\Scripts\python.exe .\calling_agent\main.py
.\calling_agent\.venv\Scripts\python.exe .\calling_agent\main.py call +15551234567
```

### HTTP/WebSocket contract

| Endpoint | Method / access | Result |
| --- | --- | --- |
| `/health` | GET | App status, provider, configured model and phone digit setting; no provider connectivity test |
| `/voice?token=YOUR_WEBHOOK_TOKEN` | GET or POST; exact shared-token check | NCCO JSON; 403 for wrong/missing token; 500 for missing public URL/token configuration |
| `/media-stream` | WebSocket; `Authorization: Bearer <shared token>` | Audio bridge; close code 1008 for invalid authorization; 1011 for missing Gemini key or session failure |
| Event/fallback endpoints | Not implemented | Do not configure invented `/event` or `/fallback` routes |

For inbound calls, configure the Voice application's answer URL as `https://YOUR_PUBLIC_HOST/voice?token=YOUR_WEBHOOK_TOKEN`. Outbound requests populate that same URL automatically. The NCCO supplies WebSocket authorization; the audio URL does not need a token query parameter.

## Offline verification and troubleshooting

```powershell
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

| Checks | Coverage |
| --- | --- |
| Seven form/workflow tests | Confirmation types, missing/invalid fields, verified completion, later changes, retry cap, misleading writes, corrupt/readback errors, skips and distinct weekday offers |
| Three webhook tests | Authorized NCCO shape, rejected answer/WebSocket access, missing configuration and health response |
| Fixtures | Temporary local JSON files and fictional answers; no API calls or chargeable phone calls |

| Symptom | Check |
| --- | --- |
| Health succeeds, call fails | Health tests only the app; verify public `/voice` reachability, configuration and provider error response |
| `/voice` returns 403 | Shared token in the answer URL must match `.env`; restart after config changes |
| WebSocket shows 101 | Expected HTTP-to-WebSocket upgrade; inspect later session/trace events for failures |
| WebSocket closes / silence | Inspect token/model configuration, server exception, audio windows and provider/tunnel connectivity |
| Port already in use | An app is already bound; use one server instance or change `PORT` and tunnel target together |
| Tunnel times out during a call | Confirm the host's internet connection stays active while the phone is in use |
| Model unavailable | Select an accessible native-audio Live model; sample preview IDs can become unavailable |

No numerical voice accuracy, error-reduction percentage or end-to-end latency benchmark is claimed by these regression tests. Those require labelled/live evaluations with explicit measurement boundaries.

## Files, dependencies and limits

| File | Purpose |
| --- | --- |
| `main.py` | Load environment; run server or place outbound call |
| `live/app.py` | Routes, Live session, audio transport, tool declarations and dispatch |
| `live/vonage_calls.py` | Application JWT and outbound Voice API request |
| `live/agents/`, `live/workflow.py` | Schema/date helpers and per-session workflow |
| `live/validator.py`, `live/store.py` | Field checks, call state, verified JSON storage and audit events |
| `.env.example` | Placeholder configuration; actual `.env` remains local |
| `requirements.txt` | FastAPI, Uvicorn, google-genai, HTTPX, PyJWT, python-dotenv; audioop-lts marker for Python ≥3.13 |
| `tests/` | Offline checks; also run by repository CI |

- Credentials, private keys, `image.png`, caller records, transcripts, logs and local archives are Git-ignored. Query tokens may appear in tunnel/access logs; keep those private.
- The shared-token gate and development proxy-header configuration are prototype choices; this repository is not a production deployment/security certification.
- JSON replacement is local-file persistence, not a transactional multi-server database or customer directory.
- The LLM can mishear, misunderstand or ignore spoken/tool instructions. Format validation and a confirmation flag do not prove ground-truth intent.
- Handoff is guidance only; no real calendar booking, human-transfer service, cross-call memory or Active Recall integration is implemented.
- Date offers use the server's local date without caller timezone/holiday availability logic.
- The call flow is not independently labelled for intent accuracy, and no current live provider check is part of offline verification.

See the [project overview](../README.md) and [cache experiment](../agent_cache/README.md) for the broader scope and measured cache results.
