"""Fast parallel ffprobe scanner + Sony M01.XML sidecar metadata parser (LUT-free)."""
from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
FFMPEG_EXE = ROOT / "bin" / "ffmpeg.exe"
FFPROBE_EXE = ROOT / "bin" / "ffprobe.exe"

VIDEO_EXTENSIONS = {
    ".mp4", ".mov", ".mxf", ".mkv", ".avi", ".mts", ".m2ts", ".m4v", ".mpg", ".mpeg", ".ts", ".webm",
}
SKIP_DIR_NAMES = {
    "$recycle.bin", "system volume information", "__macosx", ".git",
    "adobe premiere pro auto-save", "adobe premiere pro video previews",
    "media cache", "media cache files", "peak files", "logcut_proxies", "proxies", "proxy", "thmbnl",
}


def configure_local_env() -> None:
    """Keep all caches, models, and temp files strictly inside ROOT (never writes to C:)."""
    env_map = {
        "HF_HOME": str(ROOT / "models" / "hf"),
        "HUGGINGFACE_HUB_CACHE": str(ROOT / "models" / "hf" / "hub"),
        "XDG_CACHE_HOME": str(ROOT / "cache" / "xdg"),
        "TMP": str(ROOT / "cache" / "tmp"),
        "TEMP": str(ROOT / "cache" / "tmp"),
        "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
        "HF_HUB_DISABLE_XET": "1",
    }
    for k, v in env_map.items():
        os.environ[k] = v
        if k not in ("HF_HUB_DISABLE_SYMLINKS_WARNING", "HF_HUB_DISABLE_XET"):
            Path(v).mkdir(parents=True, exist_ok=True)


def parse_fraction(val: str) -> Tuple[int, int, float]:
    if not val or val in ("0/0", "N/A"):
        return 25, 1, 25.0
    if "/" in val:
        parts = val.split("/", 1)
        try:
            n, d = int(parts[0]), int(parts[1])
            if d > 0 and n > 0:
                return n, d, n / d
        except ValueError:
            pass
    try:
        f = float(val)
        if f > 0:
            for num, den in ((24000, 1001), (30000, 1001), (60000, 1001), (120000, 1001)):
                if abs(f - num / den) < 0.02:
                    return num, den, num / den
            ri = int(round(f))
            return ri, 1, float(ri)
    except ValueError:
        pass
    return 25, 1, 25.0


def _infer_bit_depth(pix_fmt: str, bits_raw: Optional[str]) -> int:
    if bits_raw and str(bits_raw).isdigit():
        return int(bits_raw)
    pf = (pix_fmt or "").lower()
    for b in (16, 12, 10):
        if str(b) in pf or (b == 10 and "p010" in pf):
            return b
    return 8


def parse_sony_sidecar_xml(video_path: Path) -> Dict[str, Any]:
    """Read Sony XAVC/MXF sidecar XML (e.g. C0001M01.XML) for camera, lens, gamma, and OK/NG marks."""
    info: Dict[str, Any] = {}
    stem = video_path.stem
    candidates = [
        video_path.with_name(f"{stem}M01.XML"),
        video_path.with_name(f"{stem}M01.xml"),
        video_path.with_suffix(".XML"),
        video_path.with_suffix(".xml"),
    ]
    xml_path = next((p for p in candidates if p.is_file()), None)
    if xml_path is None:
        return info
    try:
        root = ET.parse(str(xml_path)).getroot()
        for elem in root.iter():
            tag = elem.tag.split("}")[-1]
            if tag == "Device":
                if elem.attrib.get("manufacturer"):
                    info["camera_make"] = elem.attrib["manufacturer"]
                if elem.attrib.get("modelName"):
                    info["camera_model"] = elem.attrib["modelName"]
            elif tag == "Lens" and elem.attrib.get("modelName"):
                info["lens_model"] = elem.attrib["modelName"]
            elif tag == "Item":
                name, val = elem.attrib.get("name", ""), elem.attrib.get("value", "")
                if name == "CaptureGammaEquation" and val:
                    info["capture_gamma"] = val
                elif name == "CaptureColorPrimaries" and val:
                    info["capture_primaries"] = val
            elif tag in ("Mark", "EssenceMark"):
                val = elem.attrib.get("value") or elem.attrib.get("type") or (elem.text or "").strip()
                if val:
                    up = val.upper()
                    if any(k in up for k in ("OK", "GOOD", "KEEP", "SHOTMARK")):
                        info["camera_flag"] = "OK"
                    elif "NG" in up or "BAD" in up:
                        info["camera_flag"] = "NG"
    except Exception:
        pass
    return info


def _infer_card_and_group(file_path: Path, root_folder: Path) -> Tuple[str, str]:
    try:
        parts = list(file_path.relative_to(root_folder).parts[:-1])
    except ValueError:
        parts = [file_path.parent.name]
    clean = [
        p for p in parts
        if p.upper() not in ("PRIVATE", "M4ROOT", "CLIP", "DCIM", "CONTENTS", "VIDEO", "STREAM", "BDMV")
    ]
    if clean:
        return clean[0], "/".join(clean[:2])
    return root_folder.name, root_folder.name


def probe_video_file(file_path: Path, root_folder: Path) -> Optional[Dict[str, Any]]:
    cmd = [
        str(FFPROBE_EXE), "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", str(file_path),
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=25, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        meta = json.loads(proc.stdout)
    except Exception:
        return None

    streams = meta.get("streams") or []
    fmt = meta.get("format") or {}
    vstream = next(
        (s for s in streams if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic", 0) == 0),
        None,
    )
    if vstream is None:
        return None

    astream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    dstream = next((s for s in streams if s.get("codec_type") == "data" and (s.get("tags") or {}).get("timecode")), None)

    merged_tags = {
        **{str(k).lower(): str(v) for k, v in (fmt.get("tags") or {}).items()},
        **{str(k).lower(): str(v) for k, v in (vstream.get("tags") or {}).items()},
    }
    sony = parse_sony_sidecar_xml(file_path)

    camera_make = (
        sony.get("camera_make")
        or merged_tags.get("com.apple.quicktime.make")
        or merged_tags.get("make")
        or merged_tags.get("manufacturer")
        or ""
    )
    camera_model = (
        sony.get("camera_model")
        or merged_tags.get("com.apple.quicktime.model")
        or merged_tags.get("model")
        or merged_tags.get("com.sony.professional.modelname")
        or ""
    )

    fps_str = vstream.get("r_frame_rate") or vstream.get("avg_frame_rate") or "25/1"
    fps_num, fps_den, fps_float = parse_fraction(fps_str)
    if fps_float > 250.0 and vstream.get("avg_frame_rate"):
        fps_num, fps_den, fps_float = parse_fraction(vstream["avg_frame_rate"])

    duration = 0.0
    for cand in (fmt.get("duration"), vstream.get("duration")):
        if cand:
            try:
                duration = float(cand)
                if duration > 0:
                    break
            except ValueError:
                pass

    total_frames = int(round(duration * fps_float)) if duration > 0 else 0
    if vstream.get("nb_frames") and str(vstream["nb_frames"]).isdigit() and int(vstream["nb_frames"]) > 0:
        total_frames = int(vstream["nb_frames"])

    start_tc = (
        merged_tags.get("timecode")
        or ((dstream.get("tags") or {}).get("timecode") if dstream else None)
        or "00:00:00:00"
    )
    creation_time = merged_tags.get("creation_time") or merged_tags.get("com.apple.quicktime.creationdate") or ""
    if not creation_time:
        try:
            creation_time = datetime.datetime.fromtimestamp(file_path.stat().st_mtime).isoformat(timespec="seconds")
        except Exception:
            creation_time = ""

    card_name, folder_group = _infer_card_and_group(file_path, root_folder)
    gamma_tag = sony.get("capture_gamma") or vstream.get("color_transfer") or ""

    return {
        "file_path": str(file_path.resolve()),
        "file_name": file_path.name,
        "file_size": file_path.stat().st_size,
        "folder_group": folder_group,
        "card_name": card_name,
        "camera_make": camera_make,
        "camera_model": camera_model,
        "lens_model": sony.get("lens_model", ""),
        "gamma_tag": gamma_tag,
        "codec": vstream.get("codec_name", ""),
        "pix_fmt": vstream.get("pix_fmt", ""),
        "bit_depth": _infer_bit_depth(vstream.get("pix_fmt", ""), vstream.get("bits_per_raw_sample")),
        "width": int(vstream.get("width") or 0),
        "height": int(vstream.get("height") or 0),
        "fps_num": fps_num,
        "fps_den": fps_den,
        "fps_float": round(fps_float, 4),
        "duration": round(duration, 4),
        "total_frames": total_frames,
        "start_tc": start_tc,
        "audio_channels": int(astream.get("channels") or 0) if astream else 0,
        "audio_sample_rate": int(astream.get("sample_rate") or 48000) if astream else 48000,
        "audio_codec": astream.get("codec_name", "") if astream else "",
        "creation_time": creation_time,
        "camera_flag": sony.get("camera_flag", ""),
    }


def discover_video_files(folders: List[str]) -> List[Tuple[Path, Path]]:
    found: List[Tuple[Path, Path]] = []
    seen: set[str] = set()
    for folder_str in folders:
        root = Path(folder_str)
        if not root.exists():
            continue
        if root.is_file():
            if root.suffix.lower() in VIDEO_EXTENSIONS and not root.name.startswith("._"):
                key = str(root.resolve()).lower()
                if key not in seen:
                    seen.add(key)
                    found.append((root, root.parent))
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIR_NAMES and not d.startswith(".")]
            for fn in filenames:
                if fn.startswith("._") or fn.startswith("."):
                    continue
                low = fn.lower()
                if low.endswith("_proxy.mp4") or low.endswith("_proxy.mov"):
                    continue
                if Path(fn).suffix.lower() in VIDEO_EXTENSIONS:
                    p = Path(dirpath) / fn
                    key = str(p.resolve()).lower()
                    if key not in seen:
                        seen.add(key)
                        found.append((p, root))
    found.sort(key=lambda pair: str(pair[0]).lower())
    return found


def scan_folders_parallel(
    folders: List[str],
    max_workers: int = 8,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> List[Dict[str, Any]]:
    pairs = discover_video_files(folders)
    total = len(pairs)
    if total == 0:
        return []
    results: List[Dict[str, Any]] = []
    done = 0
    with ThreadPoolExecutor(max_workers=min(max_workers, max(1, total))) as pool:
        futs = {pool.submit(probe_video_file, fp, root): fp for fp, root in pairs}
        for fut in as_completed(futs):
            fp = futs[fut]
            done += 1
            try:
                info = fut.result()
                if info:
                    results.append(info)
            except Exception:
                pass
            if on_progress:
                on_progress(done, total, fp.name)
    results.sort(key=lambda x: (x.get("creation_time", ""), x.get("file_name", "")))
    return results
