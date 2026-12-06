"""Unit tests for the slim LogCut CLI pipeline (Premiere XML, Sony XML, FFprobe utils)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cli.media_probe import parse_fraction, parse_sony_sidecar_xml
from cli.premiere_xml import format_srt, fps_to_xmeml_rate, tc_to_frames, win_path_to_pathurl


def test_xmeml_rates_timecodes_and_unicode_paths():
    assert fps_to_xmeml_rate(23.976) == (24, True)
    assert fps_to_xmeml_rate(25.0) == (25, False)
    assert fps_to_xmeml_rate(29.97) == (30, True)
    assert fps_to_xmeml_rate(59.94) == (60, True)
    assert tc_to_frames("01:00:00:00", 25) == 90000

    url = win_path_to_pathurl(r"E:\惊喜\拍摄 素材\C0001.MP4")
    assert url.startswith("file://localhost/E%3a/")
    assert "%20" in url and " " not in url

    srt = format_srt([(0.5, 2.25, "第一句测试")])
    assert "00:00:00,500 --> 00:00:02,250" in srt
    assert "第一句测试" in srt


def test_sony_sidecar_xml_and_fraction(tmp_path: Path):
    assert parse_fraction("24000/1001")[:2] == (24000, 1001)
    assert parse_fraction("50/1")[:2] == (50, 1)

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
    meta = parse_sony_sidecar_xml(mp4)
    assert meta["camera_make"] == "Sony"
    assert meta["camera_model"] == "ILME-FX6"
    assert meta["lens_model"] == "FE 35mm F1.4 GM"
    assert meta["capture_gamma"] == "s-log3-cine"
    assert meta["camera_flag"] == "OK"
