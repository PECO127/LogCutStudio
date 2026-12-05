"""HTTP API integration tests for LogCut Studio FastAPI server."""
from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import app


def test_core_http_endpoints():
    with TestClient(app) as client:
        r = client.get("/api/system/info")
        assert r.status_code == 200
        info = r.json()
        assert info["ffmpeg_ready"] is True
        assert info["cuda_available"] is True
        assert info["vram_total_gb"] > 0
        assert info["luts_count"] >= 17

        r = client.post("/api/system/free-vram")
        assert r.status_code == 200
        assert r.json()["ok"] is True

        r = client.get("/api/luts")
        assert r.status_code == 200
        data = r.json()
        assert len(data["luts"]) >= 17
        assert len(data["log_profiles"]) >= 17

        lut_fn = data["luts"][0]["filename"]
        r = client.get(f"/api/luts/{lut_fn}/webgl")
        assert r.status_code == 200
        wgl = r.json()
        assert wgl["size"] == 33 and len(wgl["rgba_base64"]) > 10000

        # SPA index served cleanly
        r = client.get("/")
        assert r.status_code == 200
        assert "LogCut Studio" in r.text
