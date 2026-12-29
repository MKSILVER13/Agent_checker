from __future__ import annotations

import os
import sys

from dotenv import load_dotenv
import uvicorn


if __name__ == "__main__":
    load_dotenv()
    if len(sys.argv) > 1 and sys.argv[1] == "call":
        if len(sys.argv) != 3:
            raise SystemExit("Usage: python main.py call +15551234567")
        from live.vonage_calls import place_outbound_call

        call = place_outbound_call(sys.argv[2])
        print(f"Started Vonage call {call.get('uuid', 'unknown')} (status: {call.get('status', 'started')}).")
        raise SystemExit(0)

    uvicorn.run(
        "live.app:app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        reload=os.getenv("RELOAD", "false").casefold() == "true",
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
