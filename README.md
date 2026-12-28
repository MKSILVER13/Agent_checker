# Live Form-Filling Voice Agent

This project accepts an inbound phone call, connects its live audio to Gemini Live, and uses a separate deterministic validator before writing confirmed fields to local JSON. Gemini is the caller-facing gatherer; the Python validator is the independent second role. The previous simulation is preserved only as `archive/previous_simulation.zip`.

## Call flow

1. A caller dials the Twilio phone number.
2. Twilio requests `POST /voice`. The server checks the Twilio signature and returns TwiML with a bidirectional `<Connect><Stream>` to `/media-stream`.
3. The server connects to Gemini Live. Twilio audio arrives as 8 kHz G.711 μ-law; the bridge converts it to 16 kHz PCM for Gemini. Gemini's 24 kHz PCM audio is converted back to μ-law and streamed to the caller.
4. Gemini asks for name, phone, email, and appointment preference. It repeats back sensitive-to-mishearing fields and calls `save_confirmed_field` only after caller confirmation.
5. The validator checks the field, the JSON writer saves it, and the server reads it back. The tool returns `success: 1` only after the readback matches. A `success: 0` response gives Gemini a specific clarification or recovery instruction to speak. Before the final success claim, Gemini calls `check_form_complete`, which validates every required stored field.

The validator rejects empty fields, phones that do not contain the configured number of digits, malformed email addresses, and very short appointment preferences. It intentionally does not reject a one-word or unfamiliar name. Clarification attempts are counted per field; after two failed clarifications, the tool asks Gemini to hand off. Storage writes retry once, followed by at most one corrective write after a readback mismatch.

## Requirements and setup

- Python 3.11 or newer
- A Google AI Studio API key with access to Gemini Live
- A Twilio trial or paid account and a Twilio phone number
- A public HTTPS/WSS URL for Twilio to reach the local server during development

Install packages and create local settings:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Fill in `GEMINI_API_KEY`, `TWILIO_AUTH_TOKEN`, and `PUBLIC_BASE_URL` in `.env`. In Twilio, set the phone number's incoming Voice webhook to:

```text
https://YOUR_PUBLIC_HOST/voice
```

Use `POST` for the webhook method. Then start the server:

```powershell
python main.py
```

The local health endpoint is `http://127.0.0.1:8000/health`. For a Twilio trial, call from a verified phone number. Trial calls have a Twilio announcement and trial limits.

## Environment settings

| Variable | Purpose | Default |
|---|---|---|
| `GEMINI_API_KEY` | Authenticates the Live API session | Required |
| `GEMINI_LIVE_MODEL` | Gemini Live model ID | `gemini-2.5-flash-native-audio-preview-12-2025` |
| `TWILIO_AUTH_TOKEN` | Verifies inbound Twilio webhook and stream signatures | Required |
| `PUBLIC_BASE_URL` | External HTTPS URL used to construct the Twilio WSS stream URL | Required |
| `PHONE_DIGITS` | Required phone digit count after normalization | `11` |
| `FORM_DATA_DIR` | Per-call JSON record directory | `data/live_forms` |
| `LIVE_TRACE_DIR` | Per-call JSONL audit trace directory | `reports/live_traces` |

Use fictional caller information while developing with free-tier services. Google marks free-tier Gemini API content as eligible for product improvement. Keep API keys in `.env`; do not commit that file.

## File structure

```text
Agent_checker/
├── main.py                         # Starts the live FastAPI/Uvicorn server
├── simulate.py                     # Previous scenario runner, kept for comparison
├── live/
│   ├── app.py                      # Twilio webhooks, media stream, Gemini session bridge
│   ├── store.py                    # Per-call JSON writes, readback, and audit events
│   └── validator.py                # Independent field validation and call state
├── data/
│   └── live_forms/                 # Runtime JSON record per Twilio call
├── reports/
│   └── live_traces/                # Runtime JSONL tool/validation/transcript traces
├── archive/
│   └── previous_simulation.zip     # Zipped previous project version
├── requirements.txt
├── .env.example
└── README.md
```

## Technical notes and current limits

- Gemini Live uses its function-calling interface. The Python app executes the field validator and JSON write, then returns a `FunctionResponse` to the active session so Gemini can continue speaking.
- Twilio's bidirectional stream is the phone-audio transport. The app converts between Twilio's μ-law 8 kHz stream and Gemini's PCM audio rates.
- JSON records are separate per call ID; tool events are appended to a JSONL trace. Do not place real customer data in a public repository.
- This version is inbound-call oriented. It does not yet add outbound dialing, human call transfer, production hosting, or a Telli API adapter.
- Run `python main.py` to start the live phone service. The old simulation source is not in the active project tree; it is available in the zip archive.
