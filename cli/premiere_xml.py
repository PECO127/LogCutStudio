"""Premiere Pro 2026 FCP7 XMEML v5 + Synced SRT + CMX 3600 EDL utilities."""
from __future__ import annotations

import urllib.parse
import xml.dom.minidom as minidom
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def fps_to_xmeml_rate(fps_float: float) -> Tuple[int, bool]:
    if abs(fps_float - 23.976) < 0.08:
        return 24, True
    if abs(fps_float - 29.97) < 0.08:
        return 30, True
    if abs(fps_float - 59.94) < 0.12:
        return 60, True
    if abs(fps_float - 119.88) < 0.2:
        return 120, True
    return max(1, int(round(fps_float))), False


def sec_to_frames(sec: float, fps_float: float) -> int:
    return max(0, int(round(sec * fps_float)))


def tc_to_frames(tc: str, timebase: int) -> int:
    parts = (tc or "00:00:00:00").replace(";", ":").split(":")
    if len(parts) != 4:
        return 0
    try:
        hh, mm, ss, ff = [int(p) for p in parts]
        return ((hh * 3600 + mm * 60 + ss) * timebase) + ff
    except ValueError:
        return 0


def win_path_to_pathurl(file_path: str) -> str:
    """Convert Windows path (including Chinese chars & spaces) to Premiere FCP7 XML pathurl."""
    p = str(Path(file_path).resolve()).replace("\\", "/")
    if len(p) >= 2 and p[1] == ":":
        drive = f"{p[0]}%3a"
        rest = urllib.parse.quote(p[2:], safe="/-_.!~*'()")
        return f"file://localhost/{drive}{rest}"
    return "file://localhost/" + urllib.parse.quote(p.lstrip("/"), safe="/-_.!~*'()")


def sub_el(parent: ET.Element, tag: str, text: Optional[Any] = None, attrib: Optional[Dict[str, str]] = None) -> ET.Element:
    el = ET.SubElement(parent, tag, attrib or {})
    if text is not None:
        el.text = str(text)
    return el


def add_rate(parent: ET.Element, timebase: int, ntsc: bool) -> None:
    r = sub_el(parent, "rate")
    sub_el(r, "timebase", timebase)
    sub_el(r, "ntsc", "TRUE" if ntsc else "FALSE")


def pretty_xmeml(root: ET.Element) -> str:
    raw = ET.tostring(root, encoding="utf-8")
    pretty = minidom.parseString(raw).toprettyxml(indent="  ", encoding="utf-8").decode("utf-8")
    lines = pretty.splitlines()
    if lines and lines[0].startswith("<?xml"):
        lines.insert(1, "<!DOCTYPE xmeml>")
    return "\n".join(lines) + "\n"


def _fmt_srt_time(sec: float) -> str:
    ms = int(round(max(0.0, sec) * 1000))
    hh, ms = divmod(ms, 3600000)
    mm, ms = divmod(ms, 60000)
    ss, ms = divmod(ms, 1000)
    return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"


def format_srt(entries: List[Tuple[float, float, str]]) -> str:
    return "\n".join(
        f"{idx}\n{_fmt_srt_time(s)} --> {_fmt_srt_time(e)}\n{text.strip()}\n"
        for idx, (s, e, text) in enumerate(entries, start=1)
    )
