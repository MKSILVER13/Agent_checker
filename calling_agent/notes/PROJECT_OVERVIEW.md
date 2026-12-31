# Voice Form-Filling Agent

This folder records the earlier voice-agent workstream. The runnable Vonage/Gemini implementation is in the parent [`calling_agent`](../README.md) directory.

## What was built

- A live phone-call bridge between Vonage Voice API and Gemini Live.
- A voice gatherer that collects and confirms form fields.
- A form-schema helper that supplies the required fields.
- A validator that checks values and verifies local JSON storage by reading it back.
- Caller-driven field deferral and re-selection.
- Three-at-a-time weekday suggestions for appointment preference, without repeating suggestions within a call. The suggestions are not live availability.
- Per-call JSON records, traces, and audio-transport timing logs.

The core innovation is the closed-loop verification: the agent doesn’t treat a successful tool response as proof that a value was saved correctly; it reads the JSON record back, checks it, and reports completion only after verification.

## Existing implementation

See [`../README.md`](../README.md) for setup and run instructions. No live call is placed by this documentation file.
