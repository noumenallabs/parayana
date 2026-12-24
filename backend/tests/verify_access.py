"""Verification suite for local access rules:
/audio serves only studio media, and only the studio's own page may call the API.
"""

from __future__ import annotations

import sys
import tempfile
import uuid
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient

TEST_DIR = Path(__file__).resolve().parent
BACKEND_DIR = TEST_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import STORAGE_DIR
from main import app


def verify_access() -> None:
    print("--- Verifying local access rules ---")
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        print(f"{'ok  ' if ok else 'FAIL'} {name}")
        if not ok:
            failures.append(name)

    tag = f"access_check_{uuid.uuid4().hex[:8]}"
    link = STORAGE_DIR / f"{tag}_link.wav"
    inside = STORAGE_DIR / f"{tag}.wav"
    with tempfile.TemporaryDirectory() as tmp:
        outside = Path(tmp) / "outside.wav"
        outside.write_bytes(b"outside")
        try:
            inside.write_bytes(b"0123456789")

            # Files
            res = client.get(f"/audio/{inside.name}")
            check("media in storage is served", res.status_code == 200 and res.content == b"0123456789")
            res = client.get(f"/audio/{inside.name}", headers={"Range": "bytes=2-4"})
            check("range requests still work", res.status_code == 206 and res.content == b"234")
            check("absolute path is refused", client.get(f"/audio/{outside}").status_code == 404)
            check("encoded absolute path is refused",
                  client.get(f"/audio/{quote(str(outside), safe='')}").status_code == 404)
            check("parent folders are refused", client.get("/audio/%2e%2e/main.py").status_code == 404)
            climb = quote("../" * 40 + str(outside).lstrip("/"), safe="")
            check("climbing to another folder is refused", client.get(f"/audio/{climb}").status_code == 404)
            check("the database is refused", client.get("/audio/studio.db").status_code == 404)
            try:
                link.symlink_to(outside)
            except OSError:
                print("skip links out of storage (links not permitted here)")
            else:
                check("links out of storage are refused", client.get(f"/audio/{link.name}").status_code == 404)

            # Callers
            for origin in ("http://localhost:3000", "http://127.0.0.1:3000"):
                check(f"{origin} is accepted",
                      client.get("/api/projects", headers={"Origin": origin}).status_code == 200)
            for origin in ("https://example.com", "http://localhost.example.com:3000", "null"):
                res = client.post("/api/projects/none/pause", headers={"Origin": origin})
                check(f"origin {origin} is refused",
                      res.status_code == 403 and "access-control-allow-origin" not in res.headers)
            check("other host names are refused",
                  client.get("/api/projects", headers={"Host": "example.com"}).status_code == 400)
        finally:
            link.unlink(missing_ok=True)
            inside.unlink(missing_ok=True)

    assert not failures, f"{len(failures)} access checks failed"
    print("VERIFY_PASS: access")


if __name__ == "__main__":
    verify_access()
