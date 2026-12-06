"""Unit tests for LogCut CLI (Premiere XML, Sony XML, GCC-PHAT multi-cam sync, Silence Snap)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cli.media_probe import parse_fraction, parse_sony_sidecar_xml
from cli.multicam_sync import gcc_phat_offset, snap_range_to_silence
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


def test_gcc_phat_multicam_millisecond_sync():
    """Simulate A-Cam lav mic + B-Cam noisy scratch mic starting 2.350s AFTER A-Cam."""
    sr = 8000
    rng = np.random.default_rng(42)
    # 12 seconds of broadband speech-like signal (300Hz-3000Hz modulated bursts)
    t = np.arange(sr * 12, dtype=np.float32) / sr
    env = (np.sin(2 * np.pi * 1.3 * t) > 0.0).astype(np.float32)
    voice = rng.standard_normal(sr * 12).astype(np.float32) * env

    a_cam = voice + rng.standard_normal(voice.size).astype(np.float32) * 0.03
    # B-Cam starts at +2.350s into A-Cam, with heavy scratch-mic room noise & attenuation!
    shift = int(round(2.350 * sr))
    b_cam = voice[shift:] * 0.25 + rng.standard_normal(voice.size - shift).astype(np.float32) * 0.18

    offset_sec, zscore = gcc_phat_offset(a_cam, b_cam, sr=sr)
    assert zscore >= 12.0, f"Expected strong sync peak, got z={zscore}"
    assert abs(offset_sec - 2.350) < 0.005, f"Expected +2.350s offset, got {offset_sec}s"

    # Unrelated recording must NOT lock
    unrelated = rng.standard_normal(sr * 8).astype(np.float32)
    _, z_bad = gcc_phat_offset(a_cam, unrelated, sr=sr)
    assert z_bad < 8.0, f"False positive sync on unrelated audio: z={z_bad}"


def test_snap_range_to_silence_corrects_llm_drift():
    segs = [[0.80, 6.65], [8.95, 14.20], [16.50, 21.10]]
    # Simulate LLM audio listening drifted by +0.7s on start and -0.6s on end
    in_s, out_s = snap_range_to_silence(9.65, 13.60, segs, duration=25.0, pad_before=0.12, pad_after=0.18)
    assert abs(in_s - 8.83) < 0.02, f"Expected snapped in ~8.83, got {in_s}"
    assert abs(out_s - 14.38) < 0.02, f"Expected snapped out ~14.38, got {out_s}"
