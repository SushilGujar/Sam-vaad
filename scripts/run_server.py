from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
CERT = ROOT / "certs" / "localhost.pem"
KEY = ROOT / "certs" / "localhost-key.pem"

if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def main() -> None:
    kwargs: dict = {
        "app": "app.main:app",
        "host": os.getenv("HOST", "0.0.0.0"),
        "port": int(os.getenv("PORT", "8000")),
        "reload": True,
        "reload_dirs": [str(BACKEND), str(ROOT / "frontend")],
    }
    if CERT.exists() and KEY.exists():
        kwargs["ssl_certfile"] = str(CERT)
        kwargs["ssl_keyfile"] = str(KEY)
        print(f"Starting Samvad over HTTPS using {CERT.name}: https://127.0.0.1:{kwargs['port']} (and https://localhost:{kwargs['port']})")
    else:
        print(f"Starting Samvad over HTTP: http://127.0.0.1:{kwargs['port']}")
    uvicorn.run(**kwargs)


if __name__ == "__main__":
    main()
