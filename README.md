# Live Form-Filling Voice Agent

This project connects a real phone call to Gemini Live through Vonage Voice API. Gemini gathers four form fields, and a deterministic validator checks each confirmed value before the local JSON record is updated and read back.

## Call flow

1. `python main.py call +15551234567` signs a Vonage Voice API request with the Voice Application ID and private key, then asks Vonage to call the destination.
2. Once answered, Vonage requests `GET /voice`. The app returns an NCCO `connect` action that opens a secure WebSocket to `/media-stream`.
3. Vonage sends raw 16 kHz PCM audio to the WebSocket. The app forwards it to Gemini Live and resamples Gemini's 24 kHz PCM response to 16 kHz for Vonage.
4. Gemini asks for name, phone, email, and appointment preference. The validator checks values; JSON saves are read back before being reported as successful.

## Vonage requirements

The API key and secret shown on the Vonage account page are not sufficient for Voice API call creation. Vonage requires a **Voice-enabled Application**, its **Application ID**, and the generated **private key** to sign a short-lived JWT for `POST /v1/calls`. The application also needs a Vonage Voice number as the outbound caller ID. Trial account restrictions may limit destinations or caller IDs.

In the Vonage API Dashboard, create an Application, enable Voice, generate/download its private key, and configure the answer URL as `https://YOUR_PUBLIC_HOST/voice?token=YOUR_WEBHOOK_TOKEN` if you plan to receive inbound calls. Put the downloaded key in the project folder as `private.key` (the `.gitignore` excludes it). Set the other values in `.env` as described below. The application webhook can be configured once; outbound calls use the same answer URL automatically.

## Install and configure

Use Python 3.11 or newer:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Set these `.env` values:

- `GEMINI_API_KEY`: Google AI Studio key with Gemini Live access.
- `VONAGE_APPLICATION_ID`: ID of the Voice-enabled application.
- `VONAGE_PRIVATE_KEY_PATH`: path to its downloaded private key, such as `private.key`.
- `VONAGE_FROM_NUMBER`: your Voice-enabled Vonage number, in international digits (no leading `+`).
- `VONAGE_API_BASE_URL`: regional Voice API URL; use `https://api-ap.vonage.com` for the APAC application setting.
- `PUBLIC_BASE_URL`: the current public HTTPS tunnel address.
- `VONAGE_WEBHOOK_TOKEN`: a long random value used to protect the answer webhook and media WebSocket.

The account API key and secret do not need to be copied into this app for Voice API calls. Keep `.env`, `private.key`, and `image.png` private; they are ignored by Git.

## Run

Start a public HTTPS tunnel that forwards to local port 8000, set `PUBLIC_BASE_URL` to its current address, then start the app:

```powershell
python main.py
```

Check `http://127.0.0.1:8000/health`. In a second terminal, place an outbound call:

```powershell
python main.py call +15551234567
```

Use E.164 format for the destination. Vonage must be able to reach the public `/voice` URL and establish the `wss://.../media-stream` connection. For incoming calls, set the Voice application's answer URL to the same `/voice?token=...` URL and enable the required event URL if desired.

## Configuration

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` | Gemini Live API authentication |
| `GEMINI_LIVE_MODEL` | Gemini Live model ID |
| `VONAGE_APPLICATION_ID` | Voice-enabled Vonage Application ID |
| `VONAGE_PRIVATE_KEY_PATH` | Private key for application JWT signing |
| `VONAGE_FROM_NUMBER` | Vonage Voice number used as caller ID |
| `VONAGE_API_BASE_URL` | Regional API endpoint; default `https://api-ap.vonage.com` |
| `VONAGE_WEBHOOK_TOKEN` | Shared secret for `/voice` and the WebSocket handshake |
| `PUBLIC_BASE_URL` | Public HTTPS tunnel address |
| `PHONE_DIGITS` | Required phone digit count after normalization |
| `FORM_DATA_DIR` | Per-call JSON record directory |
| `LIVE_TRACE_DIR` | Per-call JSONL trace directory |

## Project files

```text
main.py                         # Starts the service or places an outbound Vonage call
live/app.py                     # Vonage answer webhook, NCCO, WebSocket, Gemini bridge
live/vonage_calls.py            # JWT signing and Vonage outbound call API
live/store.py                   # JSON form writes, readback, and audit events
live/validator.py               # Deterministic field validation and call state
data/live_forms/                # Runtime JSON record per call
reports/live_traces/            # Runtime JSONL validation and transcript traces
archive/previous_simulation.zip # Earlier simulation checkpoint
```

The validator and JSON form storage are local prototype components. Use fictional caller information while developing and do not put customer data in a public repository.
