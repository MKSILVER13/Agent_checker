from __future__ import annotations

import os

from dotenv import load_dotenv
import uvicorn


if __name__ == "__main__":
    load_dotenv()
    uvicorn.run(
        "live.app:app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        reload=os.getenv("RELOAD", "false").casefold() == "true",
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
