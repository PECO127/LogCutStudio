"""Unit tests for LUT engine, Premiere Pro FCP7 XML generator, and Sony XML sidecar parser."""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.lut_engine import apply_lut_to_rgb, ensure_builtin_luts, get_lut_webgl_payload, list_available_luts
from app.premiere_bridge import _fps_to_xmeml_rate, _tc_to_frames, _win_path_to_pathurl
from app.scanner import _parse_fraction, _parse_sony_sidecar_xml


def test_builtin_luts_exist_and_transform_slog3():
    ensure_builtin_luts(force=False)
    luts = list_available_luts()
    assert len(luts) >= 17

    # Flat gray S-Log3 patch (mid-gray 41% IRE -> ~105/255) should stay balanced neutral gray after Rec.709 LUT
    gray_patch = np.full((16, 16, 3), 105, dtype=np.uint8)
    out = apply_lut_to_rgb(gray_patch, "Sony_SLog3_SGamut3Cine_to_Rec709.cube")
    assert out.shape == (16, 16, 3)
    mean_val = float(out.mean())
    assert 85.0 <= mean_val <= 145.0, f"Unexpected mid-gray output: {mean_val}"
    # Neutral input should stay near-neutral (small R/G/B channel spread)
    spread = float(out[0, 0].max()) - float(out[0, 0].min())
    assert spread <= 8.0, f"Color cast on neutral gray: {out[0, 0]}"

    # WebGL payload check
    wgl = get_lut_webgl_payload("Sony_SLog3_SGamut3Cine_to_Rec709.cube")
    assert wgl["size"] == 33 and wgl["width"] == 1089 and wgl["height"] == 33


def test_xmeml_rates_and_unicode_paths():
    assert _fps_to_xmeml_rate(23.976) == (24, True)
    assert _fps_to_xmeml_rate(25.0) == (25, False)
    assert _fps_to_xmeml_rate(29.97) == (30, True)
    assert _fps_to_xmeml_rate(59.94) == (60, True)
    assert _fps_to_xmeml_rate(50.0) == (50, False)

    assert _tc_to_frames("01:00:00:00", 25) == 90000
    assert _tc_to_frames("00:01:02:10", 25) == (62 * 25 + 10)

    url = _win_path_to_pathurl(r"E:\惊喜\素材 目录\C0001.MP4")
    assert url.startswith("file://localhost/E%3a/")
    assert " " not in url
    assert "%20" in url


def test_parse_fraction_and_sony_sidecar(tmp_path: Path):
    assert _parse_fraction("24000/1001")[:2] == (24000, 1001)
    assert _parse_fraction("50/1")[:2] == (50, 1)

    mp4 = tmp_path / "C0042.MP4"
    mp4.write_bytes(b"")
    xml = tmp_path / "C0042M01.XML"
    xml.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<NonRealTimeMeta>
  <Device manufacturer="Sony" modelName="ILME-FX6"/>
  <Lens modelName="FE 35mm F1.4 GM"/>
  <Item name="CaptureGammaEquation" value="s-log3-cine"/>
  <EssenceMark value="ShotMark1"/>
</NonRealTimeMeta>""",
        encoding="utf-8",
    )
    meta = _parse_sony_sidecar_xml(mp4)
    assert meta["camera_make"] == "Sony"
    assert meta["camera_model"] == "ILME-FX6"
    assert meta["lens_model"] == "FE 35mm F1.4 GM"
    assert meta["capture_gamma"] == "s-log3-cine"
    assert meta["camera_flag"] == "OK"
