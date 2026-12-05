"""RTX 5080 NVENC/NVDEC Hardware Proxy & Rec.709 Review Dailies Generator for Premiere Pro.

Preserves exact frame rate, exact start timecode, and exact audio channel layout so
Premiere Pro's 'Attach Proxies' matches seamlessly without channel-mismatch errors.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .config import CACHE_DIR, FFMPEG_EXE, PROXIES_DIR
from .database import get_clip, update_clip_fields
from .lut_engine import resolve_lut_path

logger = logging.getLogger(__name__)


def _prepare_ascii_lut(lut_path: Path) -> Path:
    """Return a LUT path whose filename is pure ASCII (safe for FFmpeg lut3d filter on Windows)."""
    if lut_path.name.isascii():
        return lut_path
    safe_dir = CACHE_DIR / "tmp" / "lut_ascii"
    safe_dir.mkdir(parents=True, exist_ok=True)
    safe_name = f"lut_{abs(hash(str(lut_path))) % 10**9}.cube"
    dst = safe_dir / safe_name
    if not dst.exists() or dst.stat().st_mtime < lut_path.stat().st_mtime:
        shutil.copy2(lut_path, dst)
    return dst


def generate_proxy_for_clip(
    clip_id: str,
    *,
    output_dir: Optional[str] = None,
    preset: str = "nvenc_h264_fast",
    resolution_height: int = 720,
    burn_lut: bool = True,
    burn_timecode: bool = False,
    overwrite: bool = False,
) -> Dict[str, Any]:
    """Generate a Premiere-ready proxy file for one clip using RTX 5080 NVENC or ProRes Proxy.

    Presets:
      - 'nvenc_h264_fast': RTX 5080 H.264 NVENC, short GOP (-g 12 -bf 0) for instant PR scrubbing (.mp4)
      - 'nvenc_hevc_compact': RTX 5080 HEVC NVENC, tiny files, short GOP (.mp4)
      - 'prores_proxy': Apple ProRes 422 Proxy (.mov) - ultra-smooth classic NLE editing
    """
    clip = get_clip(clip_id)
    if not clip:
        raise ValueError(f"Clip not found: {clip_id}")

    src_path = Path(clip["file_path"])
    if not src_path.is_file():
        raise FileNotFoundError(f"Source file missing: {src_path}")

    out_root = Path(output_dir) if output_dir else (PROXIES_DIR / clip["project_id"])
    # Preserve relative sub-card folder so duplicate C0001.MP4 from Card A and Card B never collide!
    card_sub = clip.get("card_name") or "Card"
    safe_card = "".join(ch if ch not in '<>:"/\\|?*' else "_" for ch in card_sub)
    target_dir = out_root / safe_card
    target_dir.mkdir(parents=True, exist_ok=True)

    audio_ch = int(clip.get("audio_channels") or 0)
    # Multi-channel (>2ch, e.g. Sony FX3/FX6 4-ch PCM) works most reliably inside .mov with PCM audio for PR proxy attach!
    use_mov_pcm = preset == "prores_proxy" or audio_ch > 2
    ext = ".mov" if use_mov_pcm else ".mp4"
    # Premiere Pro standard proxy suffix convention: <stem>_Proxy.<ext>
    out_path = target_dir / f"{src_path.stem}_Proxy{ext}"

    if out_path.is_file() and out_path.stat().st_size > 1024 and not overwrite:
        update_clip_fields(clip_id, {"proxy_path": str(out_path), "proxy_status": "DONE"})
        return {
            "clip_id": clip_id,
            "proxy_path": str(out_path),
            "skipped": True,
            "elapsed_sec": 0.0,
            "speed_x": 0.0,
        }

    update_clip_fields(clip_id, {"proxy_status": "RUNNING"})
    t0 = time.perf_counter()

    # Build video filter chain
    vf_parts: List[str] = []
    # Scale preserving aspect ratio & ensuring even width/height
    vf_parts.append(f"scale=-2:{int(resolution_height)}:flags=lanczos")

    lut_cwd: Optional[str] = None
    if burn_lut and clip.get("assigned_lut"):
        lut_path = resolve_lut_path(clip["assigned_lut"])
        if lut_path and lut_path.is_file():
            safe_lut = _prepare_ascii_lut(lut_path)
            lut_cwd = str(safe_lut.parent)
            vf_parts.append(f"lut3d=file='{safe_lut.name}':interp=trilinear")

    if burn_timecode:
        tc_safe = (clip.get("start_tc") or "00:00:00:00").replace(":", "\\:")
        name_safe = src_path.stem.replace("'", "").replace(":", "_")
        vf_parts.append(
            f"drawtext=text='{name_safe}  %{{pts\\:hms}}':x=24:y=h-44:fontsize=22:fontcolor=white:box=1:boxcolor=black@0.55:boxborderw=6"
        )

    vf_parts.append("format=yuv420p" if preset != "prores_proxy" else "format=yuv422p10le")
    vf_str = ",".join(vf_parts)

    def _build_cmd(use_hw_decode: bool, use_nvenc: bool) -> List[str]:
        cmd = [str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error", "-y"]
        if use_hw_decode:
            cmd += ["-hwaccel", "cuda"]
        cmd += ["-i", str(src_path)]

        # Map primary video + ALL audio streams (critical so PR Attach Proxies channel layout matches!)
        cmd += ["-map", "0:v:0", "-map", "0:a?"]
        cmd += ["-vf", vf_str]

        # Preserve exact source timecode
        tc = clip.get("start_tc")
        if tc and tc != "00:00:00:00":
            cmd += ["-timecode", tc]

        audio_args = ["-c:a", "pcm_s16le"] if use_mov_pcm else ["-c:a", "aac", "-b:a", "192k"]
        if preset == "prores_proxy":
            cmd += ["-c:v", "prores_ks", "-profile:v", "0", "-vendor", "apl0", "-qscale:v", "11"]
            cmd += audio_args
        elif preset == "nvenc_hevc_compact" and use_nvenc:
            cmd += [
                "-c:v",
                "hevc_nvenc",
                "-preset",
                "p4",
                "-rc",
                "vbr",
                "-cq",
                "26",
                "-g",
                "15",
                "-bf",
                "0",
                "-tag:v",
                "hvc1",
            ]
            cmd += audio_args
        elif use_nvenc:
            # Default: NVENC H.264 with short GOP (12 frames, 0 B-frames) -> instant J/K/L reverse scrub in PR!
            cmd += [
                "-c:v",
                "h264_nvenc",
                "-preset",
                "p4",
                "-rc",
                "vbr",
                "-cq",
                "23",
                "-g",
                "12",
                "-bf",
                "0",
                "-movflags",
                "+faststart",
            ]
            cmd += audio_args
        else:
            # CPU fallback
            cmd += [
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-g",
                "12",
                "-bf",
                "0",
                "-movflags",
                "+faststart",
            ]
            cmd += audio_args

        cmd += ["-map_metadata", "0", str(out_path)]
        return cmd

    attempts = [
        (True, preset != "prores_proxy"),
        (False, preset != "prores_proxy"),
        (False, False),
    ]
    last_err = ""
    success = False
    for hw_dec, use_nv in attempts:
        cmd = _build_cmd(hw_dec, use_nv)
        proc = subprocess.run(
            cmd,
            cwd=lut_cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=900,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 1024:
            success = True
            break
        last_err = proc.stderr.strip()
        logger.warning("Proxy attempt (hw_dec=%s, nvenc=%s) failed for %s: %s", hw_dec, use_nv, src_path.name, last_err[:240])

    elapsed = max(0.01, time.perf_counter() - t0)
    dur = float(clip.get("duration") or 0.0)
    speed_x = round(dur / elapsed, 2) if dur > 0 else 0.0

    if not success:
        update_clip_fields(clip_id, {"proxy_status": "ERROR"})
        raise RuntimeError(f"代理生成失败 ({src_path.name}): {last_err[:300]}")

    update_clip_fields(clip_id, {"proxy_path": str(out_path), "proxy_status": "DONE"})
    return {
        "clip_id": clip_id,
        "proxy_path": str(out_path),
        "skipped": False,
        "elapsed_sec": round(elapsed, 2),
        "speed_x": speed_x,
        "size_mb": round(out_path.stat().st_size / (1024 * 1024), 2),
    }


def batch_generate_proxies(
    clip_ids: List[str],
    *,
    output_dir: Optional[str] = None,
    preset: str = "nvenc_h264_fast",
    resolution_height: int = 720,
    burn_lut: bool = True,
    burn_timecode: bool = False,
    overwrite: bool = False,
    on_progress: Optional[Callable[[int, int, str, Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Generate proxies sequentially (saturates RTX 5080 NVENC cleanly without VRAM thrash)."""
    total = len(clip_ids)
    done_list: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    for idx, cid in enumerate(clip_ids, start=1):
        clip = get_clip(cid)
        cname = clip["file_name"] if clip else cid
        try:
            res = generate_proxy_for_clip(
                cid,
                output_dir=output_dir,
                preset=preset,
                resolution_height=resolution_height,
                burn_lut=burn_lut,
                burn_timecode=burn_timecode,
                overwrite=overwrite,
            )
            done_list.append(res)
            if on_progress:
                on_progress(idx, total, cname, res)
        except Exception as exc:
            errors.append({"clip_id": cid, "file_name": cname, "error": str(exc)})
            if on_progress:
                on_progress(idx, total, cname, {"error": str(exc)})

    return {
        "total": total,
        "succeeded": len(done_list),
        "failed": len(errors),
        "errors": errors,
        "output_dir": output_dir or str(PROXIES_DIR),
    }
