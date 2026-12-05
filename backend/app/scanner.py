"""Log-aware media scanner, ffprobe metadata parser, and Sony sidecar XML reader."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .config import FFMPEG_EXE, FFPROBE_EXE, SKIP_DIR_NAMES, VIDEO_EXTENSIONS
from .lut_engine import default_lut_for_profile

logger = logging.getLogger(__name__)


def _parse_fraction(val: str) -> Tuple[int, int, float]:
    if not val or val in ("0/0", "N/A"):
        return 25, 1, 25.0
    if "/" in val:
        parts = val.split("/", 1)
        try:
            n = int(parts[0])
            d = int(parts[1])
            if d > 0 and n > 0:
                return n, d, n / d
        except ValueError:
            pass
    try:
        f = float(val)
        if f > 0:
            # Map common NTSC rates to exact rationals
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
    if "16" in pf:
        return 16
    if "12" in pf:
        return 12
    if "10" in pf or "p010" in pf:
        return 10
    return 8


def _parse_sony_sidecar_xml(video_path: Path) -> Dict[str, Any]:
    """Read Sony XAVC/MXF sidecar metadata XML (e.g. C0001M01.XML next to C0001.MP4)."""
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
        tree = ET.parse(str(xml_path))
        root = tree.getroot()
        for elem in root.iter():
            tag = elem.tag.split("}")[-1]
            if tag == "Device":
                if elem.attrib.get("manufacturer"):
                    info["camera_make"] = elem.attrib["manufacturer"]
                if elem.attrib.get("modelName"):
                    info["camera_model"] = elem.attrib["modelName"]
            elif tag == "Lens":
                if elem.attrib.get("modelName"):
                    info["lens_model"] = elem.attrib["modelName"]
            elif tag == "Item":
                name = elem.attrib.get("name", "")
                val = elem.attrib.get("value", "")
                if name == "CaptureGammaEquation" and val:
                    info["capture_gamma"] = val
                elif name == "CaptureColorPrimaries" and val:
                    info["capture_primaries"] = val
                elif name == "CameraProcess" and val:
                    info["camera_process"] = val
            elif tag == "Mark" or tag == "EssenceMark":
                val = elem.attrib.get("value") or elem.attrib.get("type") or (elem.text or "").strip()
                if val:
                    up = val.upper()
                    if any(k in up for k in ("OK", "GOOD", "KEEP", "SHOTMARK")):
                        info["camera_flag"] = "OK"
                    elif "NG" in up or "BAD" in up:
                        info["camera_flag"] = "NG"
    except Exception as exc:
        logger.debug("Sony XML parse skipped for %s: %s", xml_path, exc)
    return info


def _detect_log_profile(
    file_path: Path,
    camera_make: str,
    camera_model: str,
    tags: Dict[str, str],
    vstream: Dict[str, Any],
    sony_meta: Dict[str, Any],
) -> Tuple[str, float]:
    """Infer camera Log profile + confidence from metadata, sidecars, and path hints."""
    # Combine searchable metadata text
    gamma_xml = (sony_meta.get("capture_gamma") or "").lower()
    prim_xml = (sony_meta.get("capture_primaries") or "").lower()
    blob = " ".join(
        [
            file_path.name,
            str(file_path.parent.name),
            str(file_path.parent.parent.name) if file_path.parent.parent else "",
            camera_make,
            camera_model,
            gamma_xml,
            prim_xml,
            vstream.get("color_transfer", ""),
            vstream.get("color_primaries", ""),
            vstream.get("color_space", ""),
            " ".join(f"{k}={v}" for k, v in tags.items()),
        ]
    ).lower()

    # 1. Authoritative Sony XML metadata
    if gamma_xml:
        if "s-log3" in gamma_xml or "slog3" in gamma_xml:
            if "cine" in gamma_xml or "cine" in prim_xml:
                return "Sony S-Log3 / S-Gamut3.Cine", 0.99
            return "Sony S-Log3 / S-Gamut3", 0.98
        if "s-log2" in gamma_xml or "slog2" in gamma_xml:
            return "Sony S-Log2", 0.98
        if "rec709" in gamma_xml or "s-cinetone" in gamma_xml:
            return "Rec.709 (标准色彩)", 0.95

    # 2. Explicit Log keywords in metadata / folder / filename
    keyword_rules = [
        (r"s[-_ ]?log3.*cine|slog3.*cine|sgamut3\.?cine", "Sony S-Log3 / S-Gamut3.Cine", 0.95),
        (r"s[-_ ]?log3|slog3", "Sony S-Log3 / S-Gamut3.Cine", 0.92),
        (r"s[-_ ]?log2|slog2", "Sony S-Log2", 0.92),
        (r"c[-_ ]?log3|clog3|canon\s*log\s*3", "Canon C-Log3", 0.93),
        (r"c[-_ ]?log2|clog2|canon\s*log\s*2", "Canon C-Log2", 0.93),
        (r"c[-_ ]?log\b|clog\b|canon\s*log", "Canon C-Log", 0.90),
        (r"v[-_ ]?log|vlog", "Panasonic V-Log", 0.93),
        (r"d[-_ ]?log[-_ ]?m|dlog[-_ ]?m", "DJI D-Log M", 0.94),
        (r"d[-_ ]?log\b|dlog\b", "DJI D-Log", 0.92),
        (r"apple[-_ ]?log|com\.apple\.quicktime.*log", "Apple Log", 0.95),
        (r"f[-_ ]?log2|flog2", "Fujifilm F-Log2", 0.93),
        (r"f[-_ ]?log\b|flog\b", "Fujifilm F-Log", 0.91),
        (r"logc4|arri.*logc4", "ARRI LogC4", 0.95),
        (r"logc3|logc\b|arri", "ARRI LogC3", 0.90),
        (r"log3g10|redwidegamut", "RED Log3G10", 0.94),
        (r"n[-_ ]?log|nlog", "Nikon N-Log", 0.92),
        (r"bmd.*gen5|blackmagic.*film|braw", "Blackmagic Film Gen5", 0.90),
    ]
    for pattern, profile, conf in keyword_rules:
        if re.search(pattern, blob):
            return profile, conf

    # 3. Color transfer tag hints (e.g. arib-std-b67 / smpte2084 / log)
    ct = (vstream.get("color_transfer") or "").lower()
    if "log" in ct:
        if "sony" in blob:
            return "Sony S-Log3 / S-Gamut3.Cine", 0.85
        if "canon" in blob:
            return "Canon C-Log3", 0.85
        if "panasonic" in blob or "lumix" in blob:
            return "Panasonic V-Log", 0.85
        if "apple" in blob:
            return "Apple Log", 0.85
        return "Generic Log (通用灰片)", 0.75

    # 4. Camera make + 10-bit cinema hint (will be refined by pixel-level check in QC!)
    bit_depth = _infer_bit_depth(vstream.get("pix_fmt", ""), vstream.get("bits_per_raw_sample"))
    if bit_depth >= 10:
        if any(k in blob for k in ("ilme-", "fx3", "fx6", "fx30", "a7s", "sony")):
            return "Sony S-Log3 / S-Gamut3.Cine", 0.65
        if "dji" in blob:
            return "DJI D-Log M", 0.65
        if "panasonic" in blob or "lumix" in blob:
            return "Panasonic V-Log", 0.65
        if "canon" in blob:
            return "Canon C-Log3", 0.65
        if "fujifilm" in blob or "fuji" in blob:
            return "Fujifilm F-Log2", 0.65
        if "blackmagic" in blob:
            return "Blackmagic Film Gen5", 0.65

    return "Rec.709 (标准色彩)", 0.55


def _infer_card_and_group(file_path: Path, root_folder: Path) -> Tuple[str, str]:
    """Extract readable shooting card/camera group from camera folder structure."""
    try:
        rel = file_path.relative_to(root_folder)
        parts = list(rel.parts[:-1])
    except ValueError:
        parts = [file_path.parent.name]

    # Strip boilerplate Sony/Canon/DJI inner paths like PRIVATE/M4ROOT/CLIP or DCIM/100MEDIA
    clean = [
        p
        for p in parts
        if p.upper() not in ("PRIVATE", "M4ROOT", "CLIP", "DCIM", "CONTENTS", "VIDEO", "STREAM", "BDMV")
    ]
    if clean:
        card = clean[0]
        group = "/".join(clean[:2])
    else:
        card = root_folder.name
        group = root_folder.name
    return card, group


def probe_video_file(file_path: Path, root_folder: Path) -> Optional[Dict[str, Any]]:
    """Run ffprobe + Sony sidecar XML reader on a single video file."""
    cmd = [
        str(FFPROBE_EXE),
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(file_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        meta = json.loads(proc.stdout)
    except Exception as exc:
        logger.warning("ffprobe failed for %s: %s", file_path, exc)
        return None

    streams = meta.get("streams") or []
    fmt = meta.get("format") or {}
    vstream = next((s for s in streams if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic", 0) == 0), None)
    if vstream is None:
        return None

    astream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    dstream = next((s for s in streams if s.get("codec_type") == "data" and (s.get("tags") or {}).get("timecode")), None)

    fmt_tags = {str(k).lower(): str(v) for k, v in (fmt.get("tags") or {}).items()}
    v_tags = {str(k).lower(): str(v) for k, v in (vstream.get("tags") or {}).items()}
    merged_tags = {**fmt_tags, **v_tags}

    sony_meta = _parse_sony_sidecar_xml(file_path)

    camera_make = (
        sony_meta.get("camera_make")
        or merged_tags.get("com.apple.quicktime.make")
        or merged_tags.get("make")
        or merged_tags.get("manufacturer")
        or ""
    )
    camera_model = (
        sony_meta.get("camera_model")
        or merged_tags.get("com.apple.quicktime.model")
        or merged_tags.get("model")
        or merged_tags.get("com.sony.professional.modelname")
        or ""
    )
    if not camera_make:
        enc = (merged_tags.get("encoder") or merged_tags.get("handler_name") or file_path.name).lower()
        if "dji" in enc:
            camera_make = "DJI"
        elif "sony" in enc or re.match(r"^c\d{4}", file_path.stem.lower()):
            camera_make = "Sony"
        elif "canon" in enc:
            camera_make = "Canon"
        elif "apple" in enc or "iphone" in enc:
            camera_make = "Apple"
        elif "panasonic" in enc or "lumix" in enc:
            camera_make = "Panasonic"
        elif "fuji" in enc:
            camera_make = "Fujifilm"
        elif "arri" in enc:
            camera_make = "ARRI"
        elif "blackmagic" in enc:
            camera_make = "Blackmagic"

    fps_str = vstream.get("r_frame_rate") or vstream.get("avg_frame_rate") or "25/1"
    fps_num, fps_den, fps_float = _parse_fraction(fps_str)
    # Guard against crazy tbr like 90000/1 when avg_frame_rate is sane
    if fps_float > 250.0 and vstream.get("avg_frame_rate"):
        fps_num, fps_den, fps_float = _parse_fraction(vstream["avg_frame_rate"])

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
    if vstream.get("nb_frames") and str(vstream["nb_frames"]).isdigit():
        nf = int(vstream["nb_frames"])
        if nf > 0:
            total_frames = nf

    start_tc = (
        merged_tags.get("timecode")
        or ((dstream.get("tags") or {}).get("timecode") if dstream else None)
        or "00:00:00:00"
    )

    creation_time = (
        merged_tags.get("creation_time")
        or merged_tags.get("com.apple.quicktime.creationdate")
        or ""
    )
    if not creation_time:
        try:
            import datetime

            mtime = file_path.stat().st_mtime
            creation_time = datetime.datetime.fromtimestamp(mtime).isoformat(timespec="seconds")
        except Exception:
            creation_time = ""

    log_profile, log_conf = _detect_log_profile(
        file_path=file_path,
        camera_make=camera_make,
        camera_model=camera_model,
        tags=merged_tags,
        vstream=vstream,
        sony_meta=sony_meta,
    )
    assigned_lut = default_lut_for_profile(log_profile)
    card_name, folder_group = _infer_card_and_group(file_path, root_folder)

    try:
        rel_path = str(file_path.relative_to(root_folder))
    except ValueError:
        rel_path = file_path.name

    return {
        "file_path": str(file_path.resolve()),
        "file_name": file_path.name,
        "relative_path": rel_path,
        "file_size": file_path.stat().st_size,
        "folder_group": folder_group,
        "card_name": card_name,
        "camera_make": camera_make,
        "camera_model": camera_model,
        "lens_model": sony_meta.get("lens_model", ""),
        "log_profile": log_profile,
        "log_confidence": log_conf,
        "assigned_lut": assigned_lut,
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
        "camera_flag": sony_meta.get("camera_flag", ""),
    }


def discover_video_files(folders: List[str]) -> List[Tuple[Path, Path]]:
    """Recursively discover all video files across multiple camera/card folders."""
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
            # Prune cache/proxy/system directories in-place
            dirnames[:] = [
                d for d in dirnames if d.lower() not in SKIP_DIR_NAMES and not d.startswith(".")
            ]
            for fn in filenames:
                if fn.startswith("._") or fn.startswith("."):
                    continue
                lower_fn = fn.lower()
                if lower_fn.endswith("_proxy.mp4") or lower_fn.endswith("_proxy.mov"):
                    continue
                ext = Path(fn).suffix.lower()
                if ext in VIDEO_EXTENSIONS:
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
    """Discover and probe all video files in parallel."""
    pairs = discover_video_files(folders)
    total = len(pairs)
    if total == 0:
        return []

    results: List[Dict[str, Any]] = []
    completed = 0
    with ThreadPoolExecutor(max_workers=min(max_workers, max(1, total))) as pool:
        future_map = {pool.submit(probe_video_file, fp, root): fp for fp, root in pairs}
        for fut in as_completed(future_map):
            fp = future_map[fut]
            completed += 1
            try:
                info = fut.result()
                if info:
                    results.append(info)
            except Exception as exc:
                logger.warning("Probe error on %s: %s", fp, exc)
            if on_progress:
                on_progress(completed, total, fp.name)

    results.sort(key=lambda x: (x.get("creation_time", ""), x.get("file_name", "")))
    return results
