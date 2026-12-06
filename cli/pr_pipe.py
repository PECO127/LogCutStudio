"""LogCut CLI Pipeline (pr_pipe.py) — Two-Stage AI Video Triage & Premiere Pro Bridge.

Designed for conversational AI-assisted editing of hundreds of GB of raw/Log footage:
  Stage 1 (Local GPU, 0 API cost):
    - `scan`          : Fast parallel ffprobe + Sony M01.XML metadata + physical QC (no LUT needed)
    - `log-shots`     : Local Qwen3-VL-4B GGUF (via llama-server, ~3.4GB VRAM -> RTX 5060/5080 safe)
                        or optional cloud OpenAI-compatible VLM API -> structured Chinese shot_log.md/json
    - `transcribe`    : Local Faster-Whisper CUDA -> word/sentence transcripts.md/json
  Stage 2 (Agent visual inspection + editorial rough cut):
    - `contact-sheet` : Generates crisp timestamped tile sheets for shortlisted clips (or 1fps strip for 1 clip)
                        so the cloud agent inspects exact framing/expressions using minimal tokens
    - `build-xml`     : Compiles a multi-track cut_plan.json (V1 A-roll, V2 B-roll overlays, V3 disabled alts,
                        organized Bins, markers, synced SRT) into Premiere Pro 2026 FCP7 XMEML v5
    - `cut-silence`   : Direct loudness-based silence/dead-air removal to Premiere XML
    - `proxy`         : Fast NVENC short-GOP clean proxies (no LUT baked by default, TC & 4ch audio intact)
"""
from __future__ import annotations

import argparse
import base64
import datetime
import json
import math
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.dom.minidom as minidom
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cli.media_probe import FFMPEG_EXE, configure_local_env, scan_folders_parallel
from cli.multicam_sync import (
    analyze_audio_profile,
    export_compact_mp3,
    snap_range_to_silence,
    sync_multicam_clips,
)
from cli.premiere_xml import (
    add_rate as _add_rate,
    format_srt as _format_srt,
    fps_to_xmeml_rate as _fps_to_xmeml_rate,
    pretty_xmeml as _pretty_xml,
    sec_to_frames as _sec_to_frames,
    sub_el as _sub,
    tc_to_frames as _tc_to_frames,
    win_path_to_pathurl as _win_path_to_pathurl,
)

configure_local_env()

import cv2
import numpy as np

LLAMA_SERVER_EXE = ROOT / "bin" / "llama" / "llama-server.exe"
DEFAULT_VLM_MODEL = ROOT / "models" / "vlm" / "Qwen3VL-4B-Instruct-Q4_K_M.gguf"
DEFAULT_VLM_MMPROJ = ROOT / "models" / "vlm" / "mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf"


# ---------------------------- Utilities ----------------------------

def _write_jpeg(rgb: np.ndarray, path: Path, quality: int = 84) -> Path:
    """Chinese-path-safe JPEG writer on Windows (never uses cv2.imwrite)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise RuntimeError(f"Failed encoding JPEG: {path}")
    path.write_bytes(buf.tobytes())
    return path


def _fixed_gain_for_qc(rgb: np.ndarray) -> np.ndarray:
    """Fixed monotonic contrast gain for LUT-free sharpness/motion QC (never inflates blurred frames)."""
    # Maps typical Log [24..235] -> [0..255] with a fixed slope so out-of-focus frames stay authentically soft
    f = (rgb.astype(np.float32) - 22.0) * 1.28
    return np.clip(f, 0, 255).astype(np.uint8)


def _auto_contrast_stretch(rgb: np.ndarray) -> np.ndarray:
    """Fast, zero-LUT percentile contrast stretch (used ONLY for machine sharpness/readability)."""
    f = rgb.astype(np.float32)
    lo = float(np.percentile(f, 1.5))
    hi = float(np.percentile(f, 98.5))
    if hi - lo < 12.0:
        return rgb
    stretched = np.clip((f - lo) * (255.0 / (hi - lo)), 0, 255)
    # Mild gentle saturation boost if extremely flat (Log) so VLM distinguishes sky/skin/lights accurately
    u8 = stretched.astype(np.uint8)
    hsv = cv2.cvtColor(u8, cv2.COLOR_RGB2HSV).astype(np.float32)
    if float(np.mean(hsv[..., 1])) < 55.0:
        hsv[..., 1] = np.clip(hsv[..., 1] * 1.45, 0, 255)
        u8 = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB)
    return u8


def _fmt_ts(sec: float) -> str:
    sec = max(0.0, float(sec))
    m = int(sec // 60)
    s = sec - m * 60
    return f"{m:02d}:{s:04.1f}"


def _fmt_size(b: int) -> str:
    if b <= 0:
        return "0B"
    for u in ("B", "KB", "MB", "GB", "TB"):
        if b < 1024 or u == "TB":
            return f"{b:.1f}{u}"
        b /= 1024.0
    return f"{b:.1f}TB"


def _decode_frames(
    file_path: str,
    duration: float,
    width: int,
    height: int,
    *,
    sample_fps: Optional[float] = None,
    target_w: int = 480,
    start_sec: Optional[float] = None,
    end_sec: Optional[float] = None,
) -> List[Tuple[float, np.ndarray]]:
    dur = max(0.2, duration)
    s0 = max(0.0, start_sec or 0.0)
    s1 = min(dur, end_sec) if end_sec is not None else dur
    span = max(0.2, s1 - s0)

    if sample_fps is None:
        if span <= 12.0:
            sample_fps = 2.0
        elif span <= 60.0:
            sample_fps = 1.0
        else:
            sample_fps = max(0.2, min(0.6, 90.0 / span))

    aspect = (width / height) if (width > 0 and height > 0) else (16.0 / 9.0)
    out_w = target_w
    out_h = max(64, int(round(out_w / aspect / 2.0)) * 2)
    vf = f"fps={sample_fps:.4f},scale={out_w}:{out_h}:flags=fast_bilinear"

    def _run(use_cuda: bool) -> bytes:
        cmd = [str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error"]
        if use_cuda:
            cmd += ["-hwaccel", "cuda"]
        if start_sec is not None and start_sec > 0.05:
            cmd += ["-ss", f"{s0:.3f}"]
        cmd += ["-i", file_path]
        if end_sec is not None:
            cmd += ["-t", f"{span:.3f}"]
        cmd += ["-an", "-sn", "-dn", "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=180,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.stdout if proc.returncode == 0 else b""

    raw = _run(True) or _run(False)
    if not raw:
        return []
    fbytes = out_w * out_h * 3
    n = len(raw) // fbytes
    if n <= 0:
        return []
    arr = np.frombuffer(raw[: n * fbytes], dtype=np.uint8).reshape((n, out_h, out_w, 3))
    dt = 1.0 / sample_fps
    return [(round(min(s1, s0 + i * dt + dt * 0.25), 2), arr[i].copy()) for i in range(n)]


def _extract_exact_frames(file_path: str, timestamps: List[float], target_w: int = 480) -> List[Tuple[float, np.ndarray]]:
    """Seek and extract exact frames at specific timestamps (fast keyframe seek for large 4K files)."""
    out: List[Tuple[float, np.ndarray]] = []
    for ts in timestamps:
        cmd = [
            str(FFMPEG_EXE),
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{max(0.0, ts):.3f}",
            "-i",
            file_path,
            "-frames:v",
            "1",
            "-vf",
            f"scale={target_w}:-2:flags=fast_bilinear",
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "-q:v",
            "4",
            "-",
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and proc.stdout:
            buf = np.frombuffer(proc.stdout, dtype=np.uint8)
            bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR)
            if bgr is not None:
                out.append((round(ts, 2), cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)))
    return out


def _draw_label(img_rgb: np.ndarray, text: str, bottom_text: str = "") -> np.ndarray:
    canvas = img_rgb.copy()
    h, w = canvas.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = max(0.42, min(0.7, w / 720.0))
    thick = 1 if scale < 0.55 else 2

    if text:
        (tw, th), _ = cv2.getTextSize(text, font, scale, thick)
        cv2.rectangle(canvas, (4, 4), (min(w - 4, tw + 14), th + 14), (10, 12, 16), -1)
        cv2.putText(canvas, text, (9, th + 9), font, scale, (250, 204, 21), thick, cv2.LINE_AA)
    if bottom_text:
        (tw, th), _ = cv2.getTextSize(bottom_text, font, scale, thick)
        cv2.rectangle(canvas, (4, h - th - 14), (min(w - 4, tw + 14), h - 4), (10, 12, 16), -1)
        cv2.putText(canvas, bottom_text, (9, h - 9), font, scale, (235, 240, 245), thick, cv2.LINE_AA)
    return canvas


def _make_grid_image(tiles: List[np.ndarray], cols: int, tile_w: int = 448) -> np.ndarray:
    if not tiles:
        return np.zeros((252, tile_w, 3), dtype=np.uint8)
    h0, w0 = tiles[0].shape[:2]
    tile_h = max(64, int(round(tile_w * (h0 / max(1, w0)) / 2.0)) * 2)
    rows = math.ceil(len(tiles) / cols)
    canvas = np.full((rows * tile_h, cols * tile_w, 3), 14, dtype=np.uint8)
    for idx, t in enumerate(tiles):
        r, c = divmod(idx, cols)
        rs = cv2.resize(t, (tile_w, tile_h), interpolation=cv2.INTER_AREA)
        canvas[r * tile_h : (r + 1) * tile_h, c * tile_w : (c + 1) * tile_w] = rs
    return canvas


# ---------------------------- 1. SCAN & PHYSICAL QC ----------------------------

def _qc_clip_fast(clip: Dict[str, Any], frames_dir: Path) -> Dict[str, Any]:
    """Fast LUT-free physical QC (sharpness, 2nd-deriv shake, black/clipped) + 4-frame filmstrip."""
    dur = float(clip.get("duration") or 0.0)
    frames = _decode_frames(
        clip["file_path"],
        dur,
        int(clip.get("width") or 1920),
        int(clip.get("height") or 1080),
        target_w=448,
    )
    if not frames:
        return {
            "tier": "REJECT",
            "sharpness": 0.0,
            "stability": 0.0,
            "overall": 0.0,
            "issues": ["无法解码"],
            "usable_ranges": [],
            "junk_ranges": [[0.0, round(dur, 2), "无法解码"]],
            "filmstrip_path": "",
        }

    prev_gray = None
    prev_vec = (0.0, 0.0)
    pts = []
    stretched_frames = []

    for ts, rgb in frames:
        # Raw luma for black / extreme clip check
        luma_raw = (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]) / 2.55
        mean_ire = float(np.mean(luma_raw))
        p95_ire = float(np.percentile(luma_raw, 95))
        clip_pct = float(np.mean(luma_raw >= 92.0)) * 100.0

        # Fixed monotonic gain for sharpness/shake (no per-frame min-max blur inflation),
        # and gentle stretch ONLY for the VLM 2x2 readability filmstrip
        qc_rgb = _fixed_gain_for_qc(rgb)
        st = _auto_contrast_stretch(rgb)
        stretched_frames.append((ts, rgb, st))

        gray = cv2.cvtColor(qc_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
        h, w = gray.shape
        roi = gray[int(h * 0.12) : int(h * 0.88), int(w * 0.12) : int(w * 0.88)]
        lap_var = float(cv2.Laplacian(roi, cv2.CV_32F).var())
        gx = cv2.Sobel(roi, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(roi, cv2.CV_32F, 0, 1, ksize=3)
        ten = float(np.mean(gx * gx + gy * gy))
        sharp = min(100.0, 0.55 * min(100.0, 20.0 * math.log1p(max(0.0, lap_var) / 6.0)) + 0.45 * min(100.0, 16.5 * math.log1p(max(0.0, ten) / 90.0)))

        stab = 100.0
        if prev_gray is not None:
            try:
                (dx, dy), resp = cv2.phaseCorrelate(prev_gray, gray)
            except Exception:
                dx, dy, resp = 0.0, 0.0, 0.0
            diag = math.hypot(w, h)
            shift_pct = (math.hypot(dx, dy) / max(diag, 1.0)) * 100.0
            if resp < 0.12:
                diff_v = float(np.mean(np.abs(gray - prev_gray))) / 255.0
                if diff_v > 0.14:
                    shift_pct = max(shift_pct, diff_v * 55.0)
            jitter = (math.hypot(dx - prev_vec[0], dy - prev_vec[1]) / max(diag, 1.0)) * 100.0
            prev_vec = (dx, dy)
            stab = max(5.0, min(100.0, 100.0 - max(0.0, (jitter - 1.8) * 6.5) - max(0.0, (shift_pct - 8.0) * 2.5)))
        prev_gray = gray

        flags = []
        if mean_ire < 12.0 and p95_ire < 18.0:
            flags.append("黑屏/欠曝")
        if sharp < 34.0:
            flags.append("失焦")
        if stab < 48.0:
            flags.append("剧烈抖动")
        if clip_pct > 28.0:
            flags.append("严重过曝")

        pts.append({"t": ts, "sharp": round(sharp, 1), "stab": round(stab, 1), "flags": flags, "bad": bool(flags)})

    # Robust core average (ignoring brief head/tail bump)
    def _core_avg(vals: List[float]) -> float:
        s = sorted(vals)
        cut = max(0, int(len(s) * 0.15))
        return round(float(np.mean(s[cut:] if len(s) > 4 else s)), 1)

    sh_avg = _core_avg([p["sharp"] for p in pts])
    st_avg = _core_avg([p["stab"] for p in pts])
    overall = round(0.55 * sh_avg + 0.45 * st_avg, 1)

    issues = []
    if sum(1 for p in pts if "失焦" in p["flags"]) / len(pts) >= 0.45 or sh_avg < 36.0:
        issues.append("失焦模糊")
    if sum(1 for p in pts if "剧烈抖动" in p["flags"]) / len(pts) >= 0.35 or st_avg < 52.0:
        issues.append("剧烈抖动")
    if sum(1 for p in pts if "严重过曝" in p["flags"]) / len(pts) >= 0.35:
        issues.append("高光过曝")
    if sum(1 for p in pts if "黑屏/欠曝" in p["flags"]) / len(pts) >= 0.5:
        issues.append("欠曝/黑屏")

    bad_ratio = sum(1 for p in pts if p["bad"]) / len(pts)
    if clip.get("camera_flag") == "NG" or bad_ratio >= 0.72 or overall < 42.0:
        tier = "REJECT"
    elif overall >= 74.0 and not issues:
        tier = "A"
    elif overall >= 56.0 and len(issues) <= 1:
        tier = "B"
    else:
        tier = "C"
    if clip.get("camera_flag") == "OK" and tier in ("B", "C"):
        tier = "A"

    # Build usable/junk time spans
    dt = dur / max(1, len(pts))
    usable_ranges: List[List[Any]] = []
    junk_ranges: List[List[Any]] = []
    cur_bad: Optional[bool] = None
    cur_s = 0.0
    cur_flags: List[str] = []

    def _flush(end_t: float):
        if cur_bad is None:
            return
        e = min(dur, max(cur_s + 0.1, end_t))
        if e - cur_s < 0.25:
            return
        if cur_bad:
            uniq = "、".join(dict.fromkeys(cur_flags))
            junk_ranges.append([round(cur_s, 2), round(e, 2), uniq])
        else:
            usable_ranges.append([round(cur_s, 2), round(e, 2)])

    for p in pts:
        seg_t = max(0.0, p["t"] - dt * 0.25)
        if cur_bad is None:
            cur_bad = p["bad"]
            cur_s = 0.0
            cur_flags = list(p["flags"])
        elif p["bad"] != cur_bad:
            _flush(seg_t)
            cur_bad = p["bad"]
            cur_s = seg_t
            cur_flags = list(p["flags"])
        else:
            cur_flags.extend(p["flags"])
    _flush(dur)

    # Save 2x2 timestamped filmstrip (auto-stretched for VLM readability) so local VLM sees full clip motion in 1 call!
    idxs = np.linspace(0, len(stretched_frames) - 1, min(4, len(stretched_frames)), dtype=int)
    tiles = []
    for idx in idxs:
        ts, _raw, st_img = stretched_frames[int(idx)]
        tiles.append(_draw_label(st_img, f"t={_fmt_ts(ts)}"))
    grid = _make_grid_image(tiles, cols=2, tile_w=448)
    safe_id = clip["clip_id"]
    strip_path = _write_jpeg(grid, frames_dir / f"{safe_id}_strip.jpg", quality=82)

    return {
        "tier": tier,
        "sharpness": sh_avg,
        "stability": st_avg,
        "overall": overall,
        "issues": issues,
        "usable_ranges": usable_ranges,
        "junk_ranges": junk_ranges,
        "filmstrip_path": str(strip_path),
    }


def cmd_scan(args: argparse.Namespace) -> None:
    out_dir = Path(args.out).resolve()
    frames_dir = out_dir / "frames"
    out_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    probed = scan_folders_parallel(args.folders, max_workers=8)
    print(f"[scan] Found {len(probed)} video clips across {len(args.folders)} folder(s).", flush=True)

    for idx, item in enumerate(probed, start=1):
        item["clip_id"] = f"c{idx:04d}"

    def _scan_one(c: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        qc_res = {} if args.skip_qc else _qc_clip_fast(c, frames_dir)
        ap_res = analyze_audio_profile(c["file_path"]) if int(c.get("audio_channels") or 0) > 0 else {
            "has_audio": False, "has_clear_voice": False, "speech_ratio": 0.0,
            "voice_band_ratio": 0.0, "snr_db": 0.0, "speech_segments": [],
        }
        return qc_res, ap_res

    if probed:
        done = 0
        with ThreadPoolExecutor(max_workers=max(1, min(6, args.workers))) as pool:
            futs = {pool.submit(_scan_one, c): c for c in probed}
            for fut in as_completed(futs):
                c = futs[fut]
                done += 1
                try:
                    qc_res, ap_res = fut.result()
                    if qc_res:
                        c["qc"] = qc_res
                    c["audio_profile"] = ap_res
                    c["role"] = "dialogue" if ap_res.get("has_clear_voice") else "broll"
                except Exception as exc:
                    c["qc"] = {"tier": "C", "issues": [str(exc)], "usable_ranges": [], "junk_ranges": [], "filmstrip_path": ""}
                    c["audio_profile"] = {"has_audio": False, "has_clear_voice": False, "speech_segments": []}
                    c["role"] = "broll"
                role_cn = "人声/同期" if c["role"] == "dialogue" else "画面B-roll"
                tier_s = (c.get("qc") or {}).get("tier", "-")
                print(f"  [{done}/{len(probed)}] {c['file_name']} -> {tier_s} [{role_cn}] {(c.get('qc') or {}).get('issues', [])}", flush=True)

    manifest = {
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "folders": [str(Path(f).resolve()) for f in args.folders],
        "clip_count": len(probed),
        "total_size_bytes": sum(int(c.get("file_size") or 0) for c in probed),
        "total_duration_sec": round(sum(float(c.get("duration") or 0.0) for c in probed), 2),
        "clips": probed,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # Compact Markdown summary for instant reading
    md_lines = [
        f"# 素材扫描与质检汇总 ({len(probed)} 条 · {_fmt_size(manifest['total_size_bytes'])} · {_fmt_ts(manifest['total_duration_sec'])})",
        "",
        "| ID | 文件名 | 初判类型 | 分辨率/帧率/位深 | 时长 | 评级 | 清晰/稳定 | 问题 | 可用区间 | 机位/卡 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for c in probed:
        qc = c.get("qc") or {}
        ap = c.get("audio_profile") or {}
        role_lbl = f"人声({ap.get('snr_db', 0):.0f}dB)" if ap.get("has_clear_voice") else "纯画面"
        usable = ", ".join(f"{a:.1f}-{b:.1f}s" for a, b in (qc.get("usable_ranges") or [])) or "-"
        issues = "、".join(qc.get("issues") or []) or "-"
        md_lines.append(
            f"| {c['clip_id']} | {c['file_name']} | {role_lbl} | {c['width']}x{c['height']} {c['fps_float']:.2f}p {c['bit_depth']}b | "
            f"{c['duration']:.1f}s | {qc.get('tier', '-')} | {qc.get('sharpness', '-')}/{qc.get('stability', '-')} | "
            f"{issues} | {usable} | {c.get('camera_model') or c.get('card_name') or '-'} |"
        )
    (out_dir / "summary.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(f"[scan] Done in {time.perf_counter()-t0:.1f}s -> {out_dir / 'manifest.json'} & summary.md", flush=True)


# ---------------------------- 1B. MULTI-CAM WAVEFORM SYNC & AUDIO PREP ----------------------------

def cmd_sync_multicam(args: argparse.Namespace) -> None:
    """Group A/B multi-cam clips & external recorders via GCC-PHAT waveform cross-correlation."""
    work_dir = Path(args.work_dir).resolve()
    manifest_path = work_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    clips: List[Dict[str, Any]] = manifest["clips"]
    by_id = {c["clip_id"]: c for c in clips}

    t0 = time.perf_counter()
    res = sync_multicam_clips(
        clips,
        max_sync_window_sec=float(args.window_sec),
        min_zscore=float(args.min_zscore),
    )

    # Persist role & exact sync offsets back into manifest.json
    for c in clips:
        c["sync_group_id"] = ""
        c["offset_from_master_sec"] = 0.0
        c["role"] = "broll"

    for grp in res["sync_groups"]:
        gid = grp["group_id"]
        for m in grp["members"]:
            c = by_id[m["clip_id"]]
            c["sync_group_id"] = gid
            c["offset_from_master_sec"] = m["offset_from_master_sec"]
            c["role"] = "sync_master" if m["is_master_audio"] else "sync_bcam"
    for pid in res["pickups"]:
        by_id[pid]["role"] = "pickup"

    manifest["multicam_sync"] = res
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (work_dir / "multicam_sync.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    md = [
        f"# 多机位波形同步与三类分组报告（耗时 {time.perf_counter()-t0:.1f}s）",
        "",
        f"- **多机位同步组 (A/B 机位对齐)**：{len(res['sync_groups'])} 组",
        f"- **单机补录/独立同期 (Pickups)**：{len(res['pickups'])} 条",
        f"- **纯画面 B-roll**：{len(res['broll'])} 条",
        "",
    ]
    if res["sync_groups"]:
        md.append("## 一、多机位同步组（精听主音轨即可，进 PR 自动按毫秒偏移叠 V2）")
        for g in res["sync_groups"]:
            md.append(f"### {g['group_id']}（主音轨：`{g['master_clip_id']} {g['master_file_name']}`）")
            for m in g["members"]:
                tag = "**[主音轨 A机]**" if m["is_master_audio"] else f"[同步机位 偏移={m['offset_from_master_sec']:+.3f}s, z={m['sync_zscore']}]"
                md.append(f"- `{m['clip_id']}` `{m['file_name']}` ({m['duration']:.1f}s, SNR={m['snr_db']}dB) {tag}")
            md.append("")
    if res["pickups"]:
        md.append("## 二、单机补录 / 独立同期（口播或画外同期声）")
        for cid in res["pickups"]:
            c = by_id[cid]
            segs = (c.get("audio_profile") or {}).get("speech_segments") or []
            seg_s = ", ".join(f"{a:.1f}-{b:.1f}s" for a, b in segs[:8])
            md.append(f"- `{cid}` `{c['file_name']}` ({c['duration']:.1f}s) · 人声段：{seg_s}")
        md.append("")
    if res["broll"]:
        md.append("## 三、纯画面 B-roll（交给 DeepSeek 写详细画面台账）")
        md.append(", ".join(f"`{cid}` {by_id[cid]['file_name']}" for cid in res["broll"]))
        md.append("")

    (work_dir / "multicam_sync.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(
        f"[sync-multicam] Done in {time.perf_counter()-t0:.1f}s: "
        f"{len(res['sync_groups'])} sync group(s), {len(res['pickups'])} pickup(s), {len(res['broll'])} B-roll -> multicam_sync.md",
        flush=True,
    )


def cmd_prep_audio(args: argparse.Namespace) -> None:
    """Extract 1:1 exact-duration 32kbps mono MP3s ONLY for SyncGroup masters & single-cam pickups."""
    work_dir = Path(args.work_dir).resolve()
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8-sig"))
    clips: List[Dict[str, Any]] = manifest["clips"]

    audio_dir = work_dir / "audio_review"
    audio_dir.mkdir(parents=True, exist_ok=True)

    filter_set = set(x.strip() for x in args.clips.split(",") if x.strip()) if args.clips else None
    targets = []
    for c in clips:
        if filter_set:
            if c["clip_id"] in filter_set or c["file_name"] in filter_set:
                targets.append(c)
        else:
            if c.get("role") in ("sync_master", "pickup", "dialogue"):
                targets.append(c)

    md = ["# 待听审同期音频清单（严格 1:1 原片时长，无裁剪，零时间轴偏移）", ""]
    extracted = []
    for c in targets:
        cid = c["clip_id"]
        out_mp3 = audio_dir / f"{cid}_{Path(c['file_name']).stem}.mp3"
        export_compact_mp3(c["file_path"], out_mp3, bitrate=args.bitrate)
        extracted.append(str(out_mp3))
        segs = (c.get("audio_profile") or {}).get("speech_segments") or []
        seg_s = ", ".join(f"{a:.2f}-{b:.2f}s" for a, b in segs)
        grp = f" [{c.get('sync_group_id')}]" if c.get("sync_group_id") else ""
        md.append(f"- **`{cid}` `{c['file_name']}`**{grp} ({c['duration']:.1f}s) → `{out_mp3}`")
        if seg_s:
            md.append(f"  - 精确静音边界语音段：{seg_s}")

    (audio_dir / "index.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(json.dumps({"mp3_files": extracted, "index": str(audio_dir / "index.md")}, ensure_ascii=False), flush=True)


# ---------------------------- 2. LOCAL VLM (Qwen3-VL-4B) OR CLOUD API SHOT LOG ----------------------------

SHOT_LOG_SYSTEM_PROMPT = (
    "你是专业影视剪辑助理。每张2x2拼图是同一条视频素材按时间顺序抽取的4个画面（左上→右上→左下→右下，带时间戳 t=MM:SS）。"
    "注意：原片可能是低对比度灰片（Log），不要评价色彩是否平淡，专注描述画面内容本身。\n"
    "单条模式请输出单个 JSON 对象；多条批量模式请严格输出 JSON 数组，每条元素必须带对应的 clip_id 字段：\n"
    '{"clip_id":"c0001","shot_scale":"特写/近景/中景/全景/航拍之一",'
    '"camera_motion":"固定/缓推/缓拉/摇镜/跟随/手持明显晃动之一",'
    '"subject":"画面核心主体与正在发生的具体动作变化（25-50字，尽量具体）",'
    '"setting":"场景地点、室内外、时段与光线特征（15-30字）",'
    '"mood":"画面氛围与适合用途（如开场空镜/过场/情绪特写/采访，10-20字）"}\n'
    "不要输出 markdown 代码块或多余解释。"
)


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_llama_ready(base_url: str, timeout_sec: int = 90) -> None:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            with _NO_PROXY_OPENER.open(f"{base_url}/health", timeout=3) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
                    if data.get("status") == "ok":
                        return
        except Exception:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"llama-server failed to become ready within {timeout_sec}s at {base_url}")


def _is_localhost_url(url: str) -> bool:
    low = (url or "").lower()
    return "://127.0.0.1" in low or "://localhost" in low or "://[::1]" in low


def _clean_json_text(raw: str) -> str:
    s = re.sub(r"<think>.*?</think>", "", raw.strip(), flags=re.S).strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.S).strip()
    return s


def _post_openai_chat(
    api_base: str,
    api_key: str,
    payload: Dict[str, Any],
    *,
    bypass_proxy: bool,
    max_retries: int = 3,
) -> str:
    url = api_base.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    body = json.dumps(payload).encode("utf-8")
    opener = _NO_PROXY_OPENER if bypass_proxy else urllib.request.build_opener()

    last_err: Optional[Exception] = None
    for attempt in range(max_retries):
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with opener.open(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"].strip()
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < max_retries:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise
        except Exception as exc:
            last_err = exc
            if attempt + 1 < max_retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
    assert last_err is not None
    raise last_err


def _call_openai_vision_batch(
    api_base: str,
    api_key: str,
    model_name: str,
    items: List[Tuple[str, Path, str]],
    *,
    detail: str = "auto",
    bypass_proxy: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """Send 1..N clip 2x2 filmstrips in a single OpenAI-compatible multimodal request."""
    if not items:
        return {}

    content_parts: List[Dict[str, Any]] = []
    if len(items) == 1:
        cid, img_p, hint = items[0]
        b64 = base64.b64encode(img_p.read_bytes()).decode("ascii")
        content_parts.append({"type": "text", "text": f"素材 {cid}（{hint}）。请输出单个严格 JSON 对象："})
        img_obj: Dict[str, Any] = {"url": f"data:image/jpeg;base64,{b64}"}
        if detail in ("auto", "low", "high"):
            img_obj["detail"] = detail
        content_parts.append({"type": "image_url", "image_url": img_obj})
    else:
        content_parts.append(
            {
                "type": "text",
                "text": f"以下共有 {len(items)} 条素材的 2x2 时间戳拼图，请严格按顺序输出包含 {len(items)} 个元素的 JSON 数组，每个元素必须包含准确的 clip_id：",
            }
        )
        for cid, img_p, hint in items:
            b64 = base64.b64encode(img_p.read_bytes()).decode("ascii")
            content_parts.append({"type": "text", "text": f"【clip_id={cid}】{hint}"})
            img_obj = {"url": f"data:image/jpeg;base64,{b64}"}
            if detail in ("auto", "low", "high"):
                img_obj["detail"] = detail
            content_parts.append({"type": "image_url", "image_url": img_obj})

    payload = {
        "model": model_name,
        "temperature": 0.15,
        "max_tokens": min(4096, 260 * len(items) + 120),
        "messages": [
            {"role": "system", "content": SHOT_LOG_SYSTEM_PROMPT},
            {"role": "user", "content": content_parts},
        ],
    }
    raw = _post_openai_chat(api_base, api_key, payload, bypass_proxy=bypass_proxy)
    cleaned = _clean_json_text(raw)

    parsed: Any = None
    try:
        parsed = json.loads(cleaned)
    except Exception:
        m = re.search(r"(\[.*\]|\{.*\})", cleaned, flags=re.S)
        if m:
            try:
                parsed = json.loads(m.group(1))
            except Exception:
                parsed = None

    results: Dict[str, Dict[str, Any]] = {}
    if len(items) == 1:
        cid = items[0][0]
        if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
            results[cid] = parsed[0]
        elif isinstance(parsed, dict):
            results[cid] = parsed
        else:
            results[cid] = {"shot_scale": "", "camera_motion": "", "subject": cleaned[:120], "setting": "", "mood": ""}
        return results

    if isinstance(parsed, list):
        valid_ids = {cid for cid, _, _ in items}
        for idx, entry in enumerate(parsed):
            if not isinstance(entry, dict):
                continue
            eid = str(entry.get("clip_id") or "").strip()
            if eid in valid_ids:
                results[eid] = entry
            elif idx < len(items):
                results[items[idx][0]] = entry
    return results


def _write_shot_log_markdown(work_dir: Path, clips: List[Dict[str, Any]], logs: Dict[str, Dict[str, Any]]) -> None:
    lines = [
        f"# 镜头内容台账（共 {len(logs)} / {len(clips)} 条）",
        "",
        "说明：本表由多模态视觉模型自动生成，供剪辑选片与 AI 对话快速定位候选镜头，随后可用 `contact-sheet` 抽取候选拼图精看确认。",
        "",
    ]
    for c in clips:
        cid = c["clip_id"]
        lg = logs.get(cid)
        if not lg:
            continue
        qc = c.get("qc") or {}
        issues = "、".join(qc.get("issues") or [])
        usable = ", ".join(f"{a:.1f}-{b:.1f}s" for a, b in (qc.get("usable_ranges") or []))
        lines.append(
            f"- **{cid} `{c['file_name']}`** ({c['duration']:.1f}s, {c['width']}x{c['height']} {c['fps_float']:.0f}p, "
            f"质检:{qc.get('tier', '-')}{('·' + issues) if issues else ''}{('·可用:' + usable) if usable else ''})\n"
            f"  - 景别/运镜：{lg.get('shot_scale', '-')} / {lg.get('camera_motion', '-')}\n"
            f"  - 画面内容：{lg.get('subject', '-')}\n"
            f"  - 环境光线：{lg.get('setting', '-')} | 氛围用途：{lg.get('mood', '-')}"
        )
    (work_dir / "shot_log.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def cmd_log_shots(args: argparse.Namespace) -> None:
    work_dir = Path(args.work_dir).resolve()
    manifest_path = work_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"找不到 {manifest_path}，请先运行 scan")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    clips: List[Dict[str, Any]] = manifest["clips"]

    log_json_path = work_dir / "shot_log.json"
    existing_logs: Dict[str, Dict[str, Any]] = (
        json.loads(log_json_path.read_text(encoding="utf-8-sig")) if log_json_path.is_file() else {}
    )

    filter_set = set(x.strip() for x in args.clips.split(",") if x.strip()) if args.clips else None
    todo = []
    for c in clips:
        cid = c["clip_id"]
        if filter_set and cid not in filter_set and c["file_name"] not in filter_set:
            continue
        if not args.force and cid in existing_logs:
            continue
        if args.skip_reject and (c.get("qc") or {}).get("tier") == "REJECT":
            continue
        if args.only_broll and c.get("role") in ("sync_master", "sync_bcam", "pickup", "dialogue"):
            continue
        todo.append(c)

    if not todo:
        _write_shot_log_markdown(work_dir, clips, existing_logs)
        print("[log-shots] All target clips already logged -> shot_log.md", flush=True)
        return

    server_proc = None
    if args.backend == "local":
        model_path = Path(args.model_path or DEFAULT_VLM_MODEL)
        mmproj_path = Path(args.mmproj_path or DEFAULT_VLM_MMPROJ)
        if not LLAMA_SERVER_EXE.is_file():
            raise FileNotFoundError(f"找不到本地推理引擎 {LLAMA_SERVER_EXE}")
        if not model_path.is_file() or not mmproj_path.is_file():
            raise FileNotFoundError(f"找不到本地 VLM 权重: {model_path} / {mmproj_path}")

        port = int(args.port) if int(args.port) > 0 else _pick_free_port()
        api_base = f"http://127.0.0.1:{port}/v1"
        api_key = "local"
        model_name = model_path.stem

        cmd = [
            str(LLAMA_SERVER_EXE),
            "-m",
            str(model_path),
            "--mmproj",
            str(mmproj_path),
            "-ngl",
            "99",
            "--ctx-size",
            "4096",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--parallel",
            "1",
            "--image-max-tokens",
            "1024",
        ]
        env = os.environ.copy()
        env["CUDA_VISIBLE_DEVICES"] = "0"
        env["CUDA_MODULE_LOADING"] = "LAZY"
        print(f"[log-shots] Starting local Qwen3-VL server ({model_path.name}) on port {port}...", flush=True)
        server_proc = subprocess.Popen(
            cmd,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    else:
        api_base = args.api_base
        api_key = args.api_key or os.environ.get("LOGCUT_API_KEY") or os.environ.get("OPENAI_API_KEY", "")
        model_name = args.model or "deepseek-v4.1-flash"
        if not api_base:
            raise ValueError("使用 --backend api 时必须提供 --api-base（如 http://127.0.0.1:8788/v1）")

    bypass_proxy = (args.backend == "local") or _is_localhost_url(api_base)
    batch_size = max(1, int(args.batch_size)) if args.backend == "api" else 1
    concurrency = max(1, min(6, int(args.concurrency))) if args.backend == "api" else 1
    detail = args.detail

    frames_dir = work_dir / "frames"
    # Pre-ensure filmstrips exist for all todo clips
    prepared: List[Tuple[Dict[str, Any], Path, str]] = []
    for c in todo:
        cid = c["clip_id"]
        strip_p = Path((c.get("qc") or {}).get("filmstrip_path") or "")
        if not strip_p.is_file():
            dur = float(c.get("duration") or 1.0)
            ts_list = list(np.linspace(min(0.3, dur * 0.1), max(0.3, dur * 0.9), 4))
            ext = _extract_exact_frames(c["file_path"], ts_list, target_w=448)
            tiles = [_draw_label(_auto_contrast_stretch(fr), f"t={_fmt_ts(t)}") for t, fr in ext]
            strip_p = _write_jpeg(_make_grid_image(tiles, cols=2, tile_w=448), frames_dir / f"{cid}_strip.jpg", quality=82)
        hint = f"{c['file_name']}, 时长{c['duration']:.1f}秒, {c['width']}x{c['height']} {c['fps_float']:.0f}fps"
        prepared.append((c, strip_p, hint))

    batches = [prepared[i : i + batch_size] for i in range(0, len(prepared), batch_size)]
    t0 = time.perf_counter()
    done_cnt = 0

    def _run_batch(batch: List[Tuple[Dict[str, Any], Path, str]]) -> Dict[str, Dict[str, Any]]:
        req_items = [(c["clip_id"], sp, h) for c, sp, h in batch]
        out_map = _call_openai_vision_batch(
            api_base, api_key, model_name, req_items, detail=detail, bypass_proxy=bypass_proxy
        )
        # Fallback to single-clip retry for any item missed in batch JSON
        for c, sp, h in batch:
            cid = c["clip_id"]
            if cid not in out_map:
                single = _call_openai_vision_batch(
                    api_base, api_key, model_name, [(cid, sp, h)], detail=detail, bypass_proxy=bypass_proxy
                )
                out_map.update(single)
        return out_map

    try:
        if args.backend == "local":
            _wait_llama_ready(f"http://127.0.0.1:{port}", timeout_sec=90)
            print("[log-shots] Local Qwen3-VL CUDA server ready!", flush=True)
        else:
            print(
                f"[log-shots] Using API {api_base} (model={model_name}, batch={batch_size}, concurrency={concurrency}, detail={detail})...",
                flush=True,
            )

        clip_name_map = {c["clip_id"]: c["file_name"] for c in todo}
        if concurrency == 1:
            for batch in batches:
                try:
                    batch_res = _run_batch(batch)
                    for cid, res in batch_res.items():
                        existing_logs[cid] = res
                        done_cnt += 1
                        print(
                            f"  [{done_cnt}/{len(todo)}] {cid} {clip_name_map.get(cid, '')} -> "
                            f"[{res.get('shot_scale', '')}/{res.get('camera_motion', '')}] {res.get('subject', '')[:45]}",
                            flush=True,
                        )
                except Exception as exc:
                    print(f"  [batch ERROR] {[c['clip_id'] for c, _, _ in batch]}: {exc}", flush=True)
                log_json_path.write_text(json.dumps(existing_logs, ensure_ascii=False, indent=2), encoding="utf-8")
                _write_shot_log_markdown(work_dir, clips, existing_logs)
        else:
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                futs = {pool.submit(_run_batch, b): b for b in batches}
                for fut in as_completed(futs):
                    b = futs[fut]
                    try:
                        batch_res = fut.result()
                        for cid, res in batch_res.items():
                            existing_logs[cid] = res
                            done_cnt += 1
                            print(
                                f"  [{done_cnt}/{len(todo)}] {cid} {clip_name_map.get(cid, '')} -> "
                                f"[{res.get('shot_scale', '')}/{res.get('camera_motion', '')}] {res.get('subject', '')[:45]}",
                                flush=True,
                            )
                    except Exception as exc:
                        print(f"  [batch ERROR] {[c['clip_id'] for c, _, _ in b]}: {exc}", flush=True)
                    log_json_path.write_text(json.dumps(existing_logs, ensure_ascii=False, indent=2), encoding="utf-8")
                    _write_shot_log_markdown(work_dir, clips, existing_logs)
    finally:
        if server_proc is not None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=8)
            except Exception:
                server_proc.kill()
            print("[log-shots] Local Qwen3-VL server stopped (VRAM released).", flush=True)

    print(f"[log-shots] Completed {done_cnt}/{len(todo)} clips in {time.perf_counter()-t0:.1f}s -> {work_dir / 'shot_log.md'}", flush=True)


# ---------------------------- 3. FASTER-WHISPER TRANSCRIPTION ----------------------------

def cmd_transcribe(args: argparse.Namespace) -> None:
    from cli.whisper_asr import extract_pcm_16k, load_whisper_model, release_whisper, transcribe_array

    work_dir = Path(args.work_dir).resolve()
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8-sig"))
    clips: List[Dict[str, Any]] = manifest["clips"]

    tr_json_path = work_dir / "transcripts.json"
    existing: Dict[str, List[Dict[str, Any]]] = (
        json.loads(tr_json_path.read_text(encoding="utf-8-sig")) if tr_json_path.is_file() else {}
    )
    filter_set = set(x.strip() for x in args.clips.split(",") if x.strip()) if args.clips else None
    todo = [
        c
        for c in clips
        if int(c.get("audio_channels") or 0) > 0
        and (args.force or c["clip_id"] not in existing)
        and (not filter_set or c["clip_id"] in filter_set or c["file_name"] in filter_set)
    ]

    if todo:
        model, device_used = load_whisper_model(args.model)
        print(f"[transcribe] Faster-Whisper ({args.model}) loaded on {device_used}", flush=True)
        try:
            for idx, c in enumerate(todo, start=1):
                cid = c["clip_id"]
                audio_np = extract_pcm_16k(c["file_path"])
                if audio_np is None or audio_np.size < 800:
                    existing[cid] = []
                    continue
                items = transcribe_array(model, audio_np, language=args.language)
                existing[cid] = items
                print(f"  [{idx}/{len(todo)}] {cid} {c['file_name']} -> {len(items)} 句", flush=True)
                tr_json_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
        finally:
            release_whisper(model)

    # Write clean human/agent-readable transcripts.md
    md = ["# 语音逐字稿汇总", ""]
    for c in clips:
        cid = c["clip_id"]
        lines = existing.get(cid) or []
        if not lines:
            continue
        md.append(f"## {cid} `{c['file_name']}` ({c['duration']:.1f}s)")
        for it in lines:
            md.append(f"- `[{_fmt_ts(it['start'])} - {_fmt_ts(it['end'])}]` {it['text']}")
        md.append("")
    (work_dir / "transcripts.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"[transcribe] Done -> {work_dir / 'transcripts.md'}", flush=True)


# ---------------------------- 4. CONTACT SHEET FOR AGENT VISUAL INSPECTION ----------------------------

def cmd_contact_sheet(args: argparse.Namespace) -> None:
    """Build crisp timestamped Contact Sheet JPEGs for Stage-2 agent visual inspection (no LUT needed)."""
    work_dir = Path(args.work_dir).resolve()
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8-sig"))
    clips: List[Dict[str, Any]] = manifest["clips"]
    by_key = {}
    for c in clips:
        by_key[c["clip_id"]] = c
        by_key[c["file_name"]] = c

    out_dir = work_dir / "sheets"
    out_dir.mkdir(parents=True, exist_ok=True)

    # Mode A: Deep-inspect a single clip at 1fps (or custom fps) over a specific time window
    if args.detail_clip:
        c = by_key.get(args.detail_clip)
        if not c:
            raise ValueError(f"找不到素材: {args.detail_clip}")
        frames = _decode_frames(
            c["file_path"],
            float(c["duration"]),
            int(c["width"]),
            int(c["height"]),
            sample_fps=args.fps,
            target_w=480,
            start_sec=args.start,
            end_sec=args.end,
        )
        tiles = []
        for ts, rgb in frames:
            im = _auto_contrast_stretch(rgb) if args.auto_contrast else rgb
            tiles.append(_draw_label(im, f"{c['clip_id']} {c['file_name']}", f"t={_fmt_ts(ts)}"))
        grid = _make_grid_image(tiles, cols=args.cols, tile_w=480)
        out_p = Path(args.out) if args.out else (out_dir / f"detail_{c['clip_id']}.jpg")
        _write_jpeg(grid, out_p, quality=86)
        print(f"[contact-sheet] Detail sheet ({len(tiles)} frames) -> {out_p}", flush=True)
        return

    # Mode B: Multi-clip candidate shortlist overview (N frames per clip across 1..K sheets)
    if args.clips:
        selected = [by_key[k.strip()] for k in args.clips.split(",") if k.strip() in by_key]
    else:
        selected = [c for c in clips if (c.get("qc") or {}).get("tier") != "REJECT"]

    per_clip = max(1, int(args.per_clip_frames))
    all_tiles: List[np.ndarray] = []
    for c in selected:
        dur = max(0.2, float(c.get("duration") or 1.0))
        if per_clip == 1:
            ts_list = [dur * 0.4]
        else:
            ts_list = list(np.linspace(min(0.25, dur * 0.1), max(0.25, dur * 0.92), per_clip))
        ext = _extract_exact_frames(c["file_path"], ts_list, target_w=448)
        for ts, rgb in ext:
            im = _auto_contrast_stretch(rgb) if args.auto_contrast else rgb
            all_tiles.append(_draw_label(im, f"{c['clip_id']} {c['file_name']}", f"t={_fmt_ts(ts)} / {dur:.1f}s"))

    max_per_sheet = int(args.cols) * int(args.rows)
    saved = []
    for page_i in range(0, max(1, len(all_tiles)), max_per_sheet):
        chunk = all_tiles[page_i : page_i + max_per_sheet]
        if not chunk:
            continue
        grid = _make_grid_image(chunk, cols=args.cols, tile_w=448)
        idx = page_i // max_per_sheet + 1
        out_p = Path(args.out) if (args.out and len(all_tiles) <= max_per_sheet) else (out_dir / f"candidates_{idx:02d}.jpg")
        _write_jpeg(grid, out_p, quality=85)
        saved.append(str(out_p))
    print(json.dumps({"sheets": saved, "clips": len(selected), "tiles": len(all_tiles)}, ensure_ascii=False), flush=True)


# ---------------------------- 5. MULTI-TRACK PREMIERE PRO XML BUILDER ----------------------------

def _build_file_el_from_dict(clip: Dict[str, Any], file_id: str, declared: set[str]) -> ET.Element:
    f_el = ET.Element("file", {"id": file_id})
    if file_id in declared:
        return f_el
    declared.add(file_id)

    fps = float(clip.get("fps_float") or 25.0)
    tb, ntsc = _fps_to_xmeml_rate(fps)
    dur_f = max(1, int(clip.get("total_frames") or _sec_to_frames(float(clip.get("duration") or 1.0), fps)))
    tc = clip.get("start_tc") or "00:00:00:00"

    _sub(f_el, "name", clip["file_name"])
    _sub(f_el, "pathurl", _win_path_to_pathurl(clip["file_path"]))
    _add_rate(f_el, tb, ntsc)
    _sub(f_el, "duration", dur_f)

    tc_el = _sub(f_el, "timecode")
    _add_rate(tc_el, tb, ntsc)
    _sub(tc_el, "string", tc)
    _sub(tc_el, "frame", _tc_to_frames(tc, tb))
    _sub(tc_el, "displayformat", "DF" if ";" in tc else "NDF")

    media = _sub(f_el, "media")
    v = _sub(media, "video")
    sc = _sub(v, "samplecharacteristics")
    _add_rate(sc, tb, ntsc)
    _sub(sc, "width", int(clip.get("width") or 1920))
    _sub(sc, "height", int(clip.get("height") or 1080))
    _sub(sc, "anamorphic", "FALSE")
    _sub(sc, "pixelaspectratio", "square")
    _sub(sc, "fielddominance", "none")

    ch = int(clip.get("audio_channels") or 0)
    if ch > 0:
        a = _sub(media, "audio")
        asc = _sub(a, "samplecharacteristics")
        _sub(asc, "depth", 16)
        _sub(asc, "samplerate", int(clip.get("audio_sample_rate") or 48000))
        _sub(a, "channelcount", min(ch, 4))
    return f_el


def cmd_build_xml(args: argparse.Namespace) -> None:
    """Build Premiere Pro 2026 FCP7 XMEML v5 (+ optional SRT) from an editorial cut_plan.json."""
    work_dir = Path(args.work_dir).resolve()
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8-sig"))
    clips: List[Dict[str, Any]] = manifest["clips"]
    by_key: Dict[str, Dict[str, Any]] = {}
    for c in clips:
        by_key[c["clip_id"]] = c
        by_key[c["file_name"]] = c
        by_key[c["file_path"]] = c

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
    seq_name = plan.get("sequence_name") or "LogCut_RoughCut"
    seq_fps = float(plan.get("fps") or clips[0].get("fps_float") or 25.0)
    seq_tb, seq_ntsc = _fps_to_xmeml_rate(seq_fps)
    seq_w = int(plan.get("width") or max(int(c.get("width") or 1920) for c in clips))
    seq_h = int(plan.get("height") or max(int(c.get("height") or 1080) for c in clips))

    root = ET.Element("xmeml", {"version": "5"})
    proj_el = _sub(root, "project")
    _sub(proj_el, "name", seq_name)
    proj_children = _sub(proj_el, "children")
    declared: set[str] = set()

    # Optional Bins
    bins_cfg: Dict[str, List[str]] = plan.get("bins") or {}
    if not bins_cfg and args.include_bins:
        for c in clips:
            tier = (c.get("qc") or {}).get("tier", "B")
            bname = {"A": "01_A级精选", "B": "02_B级可用", "C": "03_C级待定", "REJECT": "99_废片"}.get(tier, "04_其他")
            bins_cfg.setdefault(bname, []).append(c["clip_id"])

    mc_idx = 0
    for bname, keys in sorted(bins_cfg.items()):
        bin_el = _sub(proj_children, "bin")
        _sub(bin_el, "name", bname)
        bc = _sub(bin_el, "children")
        for k in keys:
            c = by_key.get(k)
            if not c:
                continue
            mc_idx += 1
            cid = f"mc-{mc_idx}"
            fid = f"file-{c['clip_id']}"
            cfps = float(c.get("fps_float") or seq_fps)
            ctb, cntsc = _fps_to_xmeml_rate(cfps)
            df = max(1, int(c.get("total_frames") or _sec_to_frames(float(c.get("duration") or 1.0), cfps)))
            ce = _sub(bc, "clip", {"id": cid})
            _sub(ce, "name", c["file_name"])
            _sub(ce, "duration", df)
            _add_rate(ce, ctb, cntsc)
            _sub(ce, "masterclipid", cid)
            m = _sub(ce, "media")
            vt = _sub(_sub(m, "video"), "track")
            vci = _sub(vt, "clipitem", {"id": f"{cid}-v"})
            _sub(vci, "name", c["file_name"])
            _sub(vci, "duration", df)
            _add_rate(vci, ctb, cntsc)
            _sub(vci, "start", 0)
            _sub(vci, "end", df)
            _sub(vci, "in", 0)
            _sub(vci, "out", df)
            vci.append(_build_file_el_from_dict(c, fid, declared))

    # Multi-track Sequence: V1 (main spine), V2 (synced B-Cam / B-roll overlay), V3 (disabled alt/backup)
    tracks_cfg = plan.get("tracks") or {}
    v1_items = list(tracks_cfg.get("V1") or [])
    v2_items = list(tracks_cfg.get("V2") or [])
    v3_items = list(tracks_cfg.get("V3_disabled") or tracks_cfg.get("V3") or [])

    # Build SyncGroup lookup so V1 master clips can auto-place millisecond-aligned B-Cam onto V2!
    sync_groups_by_master: Dict[str, List[Dict[str, Any]]] = {}
    for g in (manifest.get("multicam_sync") or {}).get("sync_groups") or []:
        mid = g["master_clip_id"]
        bcams = [m for m in g["members"] if not m["is_master_audio"]]
        if bcams:
            sync_groups_by_master[mid] = bcams

    auto_snap_all = bool(getattr(args, "auto_snap_silence", False) or plan.get("auto_snap_silence"))
    auto_bcam_all = bool(getattr(args, "auto_place_bcam", False) or plan.get("auto_place_bcam"))

    # Pre-resolve Snap-to-Silence + frame-exact synchronized B-Cam placements on V2
    resolved_v1: List[Dict[str, Any]] = []
    auto_v2: List[Dict[str, Any]] = []
    v1_cursor_f = 0
    for spec in v1_items:
        item = dict(spec)
        c = by_key.get(item.get("clip", ""))
        if not c:
            continue
        dur = float(c.get("duration") or 0.0)
        in_s = max(0.0, float(item.get("in", 0.0)))
        out_s = min(dur, float(item.get("out", dur)))
        if item.get("snap_to_silence", auto_snap_all):
            sp_segs = (c.get("audio_profile") or {}).get("speech_segments") or []
            if sp_segs:
                in_s, out_s = snap_range_to_silence(in_s, out_s, sp_segs, dur)
        item["in"] = in_s
        item["out"] = out_s
        in_f = _sec_to_frames(in_s, seq_fps)
        out_f = _sec_to_frames(out_s, seq_fps)
        seg_len_f = out_f - in_f
        if seg_len_f < 2:
            continue
        start_f = _sec_to_frames(float(item["timeline_at"]), seq_fps) if "timeline_at" in item else v1_cursor_f
        t_start = start_f / seq_fps
        v1_cursor_f = max(v1_cursor_f, start_f + seg_len_f)
        resolved_v1.append(item)

        if item.get("sync_bcam", auto_bcam_all) and c["clip_id"] in sync_groups_by_master:
            b_member = sync_groups_by_master[c["clip_id"]][0]
            bc = by_key.get(b_member["clip_id"])
            if bc:
                off = float(b_member["offset_from_master_sec"])
                # master_time = b_time + off  =>  b_time = master_time - off
                b_in_raw = in_s - off
                b_out_raw = out_s - off
                b_dur = float(bc.get("duration") or 0.0)
                b_in = max(0.0, b_in_raw)
                b_out = min(b_dur, b_out_raw)
                if b_out - b_in >= 0.15:
                    # Shift timeline_at forward if B-Cam started slightly after V1's in_s
                    b_tl = t_start + max(0.0, b_in - b_in_raw)
                    auto_v2.append(
                        {
                            "clip": bc["clip_id"],
                            "in": round(b_in, 4),
                            "out": round(b_out, 4),
                            "timeline_at": round(b_tl, 4),
                            "label": f"B机同步 {bc['file_name']}",
                            "include_audio": False,
                        }
                    )

    v1_items = resolved_v1
    v2_items = auto_v2 + v2_items

    seq_el = _sub(proj_children, "sequence", {"id": "sequence-1"})
    _sub(seq_el, "name", seq_name)
    seq_dur_el = _sub(seq_el, "duration", 0)
    _add_rate(seq_el, seq_tb, seq_ntsc)
    stc = _sub(seq_el, "timecode")
    _add_rate(stc, seq_tb, seq_ntsc)
    _sub(stc, "string", "01:00:00:00")
    _sub(stc, "frame", seq_tb * 3600)
    _sub(stc, "displayformat", "NDF")

    media = _sub(seq_el, "media")
    video = _sub(media, "video")
    vsc = _sub(_sub(video, "format"), "samplecharacteristics")
    _add_rate(vsc, seq_tb, seq_ntsc)
    _sub(vsc, "width", seq_w)
    _sub(vsc, "height", seq_h)
    _sub(vsc, "anamorphic", "FALSE")
    _sub(vsc, "pixelaspectratio", "square")
    _sub(vsc, "fielddominance", "none")

    v_tracks = [_sub(video, "track") for _ in range(3)]
    audio = _sub(media, "audio")
    asc = _sub(_sub(audio, "format"), "samplecharacteristics")
    _sub(asc, "depth", 16)
    _sub(asc, "samplerate", 48000)
    max_ch = max([min(int(c.get("audio_channels") or 0), 4) for c in clips] + [2])
    a_tracks = [_sub(audio, "track") for _ in range(max_ch)]

    v_counts = [0, 0, 0]
    a_counts = [0] * max_ch
    item_uid = 0
    max_end_f = 0
    srt_entries: List[Tuple[float, float, str]] = []

    def _place_track(items: List[Dict[str, Any]], v_idx: int, enabled: bool, with_audio: bool):
        nonlocal item_uid, max_end_f
        cursor = 0
        for spec in items:
            c = by_key.get(spec.get("clip", ""))
            if not c:
                continue
            dur = float(c.get("duration") or 0.0)
            in_s = max(0.0, float(spec.get("in", 0.0)))
            out_s = min(dur, float(spec.get("out", dur)))
            in_f = _sec_to_frames(in_s, seq_fps)
            out_f = _sec_to_frames(out_s, seq_fps)
            seg_len = out_f - in_f
            if seg_len < 2:
                continue

            start_f = _sec_to_frames(float(spec["timeline_at"]), seq_fps) if "timeline_at" in spec else cursor
            end_f = start_f + seg_len
            cursor = max(cursor, end_f)
            max_end_f = max(max_end_f, end_f)

            item_uid += 1
            v_counts[v_idx] += 1
            vc_idx = v_counts[v_idx]
            fid = f"file-{c['clip_id']}"
            vci_id = f"ci-v-{item_uid}"
            lbl = spec.get("label") or ""

            vci = _sub(v_tracks[v_idx], "clipitem", {"id": vci_id})
            _sub(vci, "name", f"{c['file_name']}" + (f" [{lbl[:18]}]" if lbl else ""))
            _sub(vci, "enabled", "TRUE" if enabled else "FALSE")
            _sub(vci, "duration", max(out_f, int(c.get("total_frames") or out_f)))
            _add_rate(vci, seq_tb, seq_ntsc)
            _sub(vci, "start", start_f)
            _sub(vci, "end", end_f)
            _sub(vci, "in", in_f)
            _sub(vci, "out", out_f)
            vci.append(_build_file_el_from_dict(c, fid, declared))

            a_links: List[Tuple[str, int, int]] = []
            a_els: List[ET.Element] = []
            ch = int(c.get("audio_channels") or 0)
            if with_audio and ch > 0 and spec.get("include_audio", True):
                for ach in range(1, min(ch, max_ch) + 1):
                    a_counts[ach - 1] += 1
                    ac_idx = a_counts[ach - 1]
                    aci_id = f"ci-a{ach}-{item_uid}"
                    a_links.append((aci_id, ach, ac_idx))
                    aci = _sub(a_tracks[ach - 1], "clipitem", {"id": aci_id})
                    a_els.append(aci)
                    _sub(aci, "name", c["file_name"])
                    _sub(aci, "enabled", "TRUE" if enabled else "FALSE")
                    _sub(aci, "duration", max(out_f, int(c.get("total_frames") or out_f)))
                    _add_rate(aci, seq_tb, seq_ntsc)
                    _sub(aci, "start", start_f)
                    _sub(aci, "end", end_f)
                    _sub(aci, "in", in_f)
                    _sub(aci, "out", out_f)
                    aci.append(_build_file_el_from_dict(c, fid, declared))
                    st = _sub(aci, "sourcetrack")
                    _sub(st, "mediatype", "audio")
                    _sub(st, "trackindex", ach)

            all_links = [(vci_id, "video", v_idx + 1, vc_idx, 1)] + [
                (aid, "audio", ach, aci_i, ach) for aid, ach, aci_i in a_links
            ]
            for target_el in [vci] + a_els:
                for lid, mtype, tidx, cidx, gidx in all_links:
                    lk = _sub(target_el, "link")
                    _sub(lk, "linkclipref", lid)
                    _sub(lk, "mediatype", mtype)
                    _sub(lk, "trackindex", tidx)
                    _sub(lk, "clipindex", cidx)
                    if mtype == "audio":
                        _sub(lk, "groupindex", gidx)

            if lbl:
                mk = _sub(seq_el, "marker")
                _sub(mk, "name", lbl[:40])
                _sub(mk, "comment", c["file_name"])
                _sub(mk, "in", start_f)
                _sub(mk, "out", end_f)

            if spec.get("subtitle"):
                srt_entries.append((start_f / seq_fps, end_f / seq_fps, spec["subtitle"]))

    _place_track(v1_items, 0, True, True)
    _place_track(v2_items, 1, True, False)  # B-roll overlays mute audio by default unless include_audio explicitly used on V1
    _place_track(v3_items, 2, False, False)

    seq_dur_el.text = str(max_end_f)
    out_xml = Path(args.out).resolve()
    out_xml.parent.mkdir(parents=True, exist_ok=True)
    out_xml.write_text(_pretty_xml(root), encoding="utf-8")

    out_srt = ""
    if srt_entries:
        srt_p = out_xml.with_suffix(".srt")
        srt_p.write_text(_format_srt(srt_entries), encoding="utf-8-sig")
        out_srt = str(srt_p)

    print(
        json.dumps(
            {
                "xml_path": str(out_xml),
                "srt_path": out_srt,
                "sequence_name": seq_name,
                "fps": seq_fps,
                "duration_sec": round(max_end_f / max(seq_fps, 1.0), 2),
                "placed_items": item_uid,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


# ---------------------------- 6. CLEAN NVENC PROXY (NO LUT BY DEFAULT) ----------------------------

def cmd_proxy(args: argparse.Namespace) -> None:
    work_dir = Path(args.work_dir).resolve()
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8-sig"))
    clips: List[Dict[str, Any]] = manifest["clips"]
    if args.only_usable:
        clips = [c for c in clips if (c.get("qc") or {}).get("tier") != "REJECT"]

    out_root = Path(args.out_dir).resolve() if args.out_dir else (work_dir / "proxies")
    out_root.mkdir(parents=True, exist_ok=True)
    done = 0
    for idx, c in enumerate(clips, start=1):
        src = Path(c["file_path"])
        card = "".join(ch if ch not in '<>:"/\\|?*' else "_" for ch in (c.get("card_name") or "Card"))
        ch = int(c.get("audio_channels") or 0)
        use_mov = args.preset == "prores_proxy" or ch > 2
        ext = ".mov" if use_mov else ".mp4"
        dst = out_root / card / f"{src.stem}_Proxy{ext}"
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.is_file() and dst.stat().st_size > 1024 and not args.overwrite:
            done += 1
            continue

        t0 = time.perf_counter()
        vf = f"scale=-2:{int(args.height)}:flags=lanczos," + ("format=yuv422p10le" if args.preset == "prores_proxy" else "format=yuv420p")
        audio_args = ["-c:a", "pcm_s16le"] if use_mov else ["-c:a", "aac", "-b:a", "192k"]

        ok = False
        for hw_dec, use_nv in ((True, args.preset != "prores_proxy"), (False, args.preset != "prores_proxy"), (False, False)):
            cmd = [str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error", "-y"]
            if hw_dec:
                cmd += ["-hwaccel", "cuda"]
            cmd += ["-i", str(src), "-map", "0:v:0", "-map", "0:a?", "-vf", vf]
            if c.get("start_tc") and c["start_tc"] != "00:00:00:00":
                cmd += ["-timecode", c["start_tc"]]
            if args.preset == "prores_proxy":
                cmd += ["-c:v", "prores_ks", "-profile:v", "0", "-vendor", "apl0", "-qscale:v", "11"]
            elif use_nv:
                cmd += ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "23", "-g", "12", "-bf", "0", "-movflags", "+faststart"]
            else:
                cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-g", "12", "-bf", "0", "-movflags", "+faststart"]
            cmd += audio_args + ["-map_metadata", "0", str(dst)]
            proc = subprocess.run(cmd, capture_output=True, timeout=900, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if proc.returncode == 0 and dst.is_file() and dst.stat().st_size > 1024:
                ok = True
                break
        if ok:
            done += 1
            spd = round(float(c.get("duration") or 0.0) / max(0.01, time.perf_counter() - t0), 1)
            print(f"  [{idx}/{len(clips)}] {dst.name} ({spd}x 实时)", flush=True)
        else:
            print(f"  [{idx}/{len(clips)}] FAILED: {src.name}", flush=True)
    print(f"[proxy] Done {done}/{len(clips)} -> {out_root}", flush=True)


# ---------------------------- 7. DIRECT LOUDNESS SILENCE CUTTER -> PR XML ----------------------------

def cmd_cut_silence(args: argparse.Namespace) -> None:
    """Direct loudness-based silence/dead-air cutter to Premiere Pro XML (no Whisper required)."""
    src = Path(args.target).resolve()
    work_dir = Path(args.work_dir).resolve() if args.work_dir else (Path(args.out).resolve().parent / "_silence_work")
    work_dir.mkdir(parents=True, exist_ok=True)

    probed = scan_folders_parallel([str(src)], max_workers=4)
    if not probed:
        raise ValueError(f"未在 {src} 发现视频素材")
    for idx, c in enumerate(probed, start=1):
        c["clip_id"] = f"c{idx:04d}"
    manifest = {"clips": probed}
    (work_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    v1_items = []
    sr = 8000
    min_sil = args.min_silence_ms / 1000.0
    pad_b = args.pad_ms / 1000.0
    pad_a = (args.pad_ms * 1.25) / 1000.0

    for c in probed:
        dur = float(c.get("duration") or 0.0)
        if dur <= 0.1:
            continue
        cmd = [
            str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error",
            "-i", c["file_path"], "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-",
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode != 0 or len(proc.stdout) < 400:
            v1_items.append({"clip": c["clip_id"], "in": 0.0, "out": dur, "label": "无音轨保留"})
            continue
        samples = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        win = int(sr * 0.025)
        n_win = len(samples) // win
        blocks = samples[: n_win * win].reshape(n_win, win)
        db = 20.0 * np.log10(np.sqrt(np.mean(blocks * blocks, axis=1) + 1e-10))
        active = db >= args.threshold_db

        raw: List[Tuple[float, float]] = []
        s_idx: Optional[int] = None
        for i, act in enumerate(active):
            if act and s_idx is None:
                s_idx = i
            elif not act and s_idx is not None:
                raw.append((max(0.0, s_idx * 0.025 - pad_b), min(dur, i * 0.025 + pad_a)))
                s_idx = None
        if s_idx is not None:
            raw.append((max(0.0, s_idx * 0.025 - pad_b), dur))

        if not raw:
            continue
        merged = [[raw[0][0], raw[0][1]]]
        for s, e in raw[1:]:
            if s - merged[-1][1] < min_sil:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        for seg_i, (s, e) in enumerate(merged, start=1):
            if e - s >= 0.15:
                v1_items.append({"clip": c["clip_id"], "in": round(s, 3), "out": round(e, 3), "label": f"人声#{seg_i}"})

    plan_path = work_dir / "silence_plan.json"
    plan_path.write_text(
        json.dumps(
            {
                "sequence_name": Path(args.out).stem,
                "fps": float(probed[0].get("fps_float") or 25.0),
                "tracks": {"V1": v1_items},
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    ns = argparse.Namespace(
        work_dir=str(work_dir),
        plan=str(plan_path),
        out=args.out,
        include_bins=True,
        auto_snap_silence=False,
        auto_place_bcam=False,
    )
    cmd_build_xml(ns)


# ---------------------------- CLI Parser ----------------------------

def main() -> None:
    p = argparse.ArgumentParser(description="LogCut Studio Two-Stage CLI Pipeline for Premiere Pro")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan", help="Scan folders, read metadata/Sony XML & run fast LUT-free physical QC")
    p_scan.add_argument("folders", nargs="+")
    p_scan.add_argument("--out", required=True, help="Output work directory on E/D drive")
    p_scan.add_argument("--workers", type=int, default=4)
    p_scan.add_argument("--skip-qc", action="store_true")
    p_scan.set_defaults(func=cmd_scan)

    p_sync = sub.add_parser("sync-multicam", help="Auto-group and millisecond-sync A/B cameras via GCC-PHAT waveform")
    p_sync.add_argument("work_dir")
    p_sync.add_argument("--window-sec", type=float, default=1200.0, help="Max audio window per clip for cross-correlation (default 20 min)")
    p_sync.add_argument("--min-zscore", type=float, default=8.5, help="Correlation confidence threshold")
    p_sync.set_defaults(func=cmd_sync_multicam)

    p_pa = sub.add_parser("prep-audio", help="Extract 1:1 exact-duration 32kbps MP3s for SyncGroup masters & pickups")
    p_pa.add_argument("work_dir")
    p_pa.add_argument("--clips", default="", help="Optional comma-separated clip_ids/filenames")
    p_pa.add_argument("--bitrate", default="32k")
    p_pa.set_defaults(func=cmd_prep_audio)

    p_log = sub.add_parser("log-shots", help="Generate structured Chinese shot_log.md/json via local Qwen3-VL-4B or cloud API")
    p_log.add_argument("work_dir")
    p_log.add_argument("--backend", choices=["local", "api"], default="local")
    p_log.add_argument("--model-path", default="")
    p_log.add_argument("--mmproj-path", default="")
    p_log.add_argument("--port", type=int, default=0, help="0 = auto-pick guaranteed free local port")
    p_log.add_argument("--api-base", default="")
    p_log.add_argument("--api-key", default="")
    p_log.add_argument("--model", default="deepseek-v4.1-flash")
    p_log.add_argument("--batch-size", type=int, default=6, help="Clips per API request when --backend api (recommended 6-8)")
    p_log.add_argument("--concurrency", type=int, default=3, help="Concurrent API workers when --backend api")
    p_log.add_argument("--detail", choices=["auto", "high", "low"], default="auto", help="Vision image detail (keep auto/high for 2x2 filmstrips)")
    p_log.add_argument("--clips", default="", help="Comma-separated clip_ids or filenames")
    p_log.add_argument("--only-broll", action="store_true", help="Only log pure B-roll clips (skip dialogue/sync groups)")
    p_log.add_argument("--skip-reject", action="store_true")
    p_log.add_argument("--force", action="store_true")
    p_log.set_defaults(func=cmd_log_shots)

    p_tr = sub.add_parser("transcribe", help="Batch Faster-Whisper CUDA speech transcription")
    p_tr.add_argument("work_dir")
    p_tr.add_argument("--model", default="small", choices=["tiny", "small", "medium", "large-v3-turbo"])
    p_tr.add_argument("--language", default="zh")
    p_tr.add_argument("--clips", default="")
    p_tr.add_argument("--force", action="store_true")
    p_tr.set_defaults(func=cmd_transcribe)

    p_cs = sub.add_parser("contact-sheet", help="Generate timestamped contact sheets for agent Stage-2 visual inspection")
    p_cs.add_argument("work_dir")
    p_cs.add_argument("--clips", default="", help="Comma-separated clip_ids or filenames")
    p_cs.add_argument("--detail-clip", default="", help="Single clip_id or filename for fine-grained timeline strip")
    p_cs.add_argument("--start", type=float, default=None)
    p_cs.add_argument("--end", type=float, default=None)
    p_cs.add_argument("--fps", type=float, default=1.0)
    p_cs.add_argument("--per-clip-frames", type=int, default=4)
    p_cs.add_argument("--cols", type=int, default=4)
    p_cs.add_argument("--rows", type=int, default=4)
    p_cs.add_argument("--auto-contrast", action="store_true", help="Optional mild contrast stretch (off by default)")
    p_cs.add_argument("--out", default="")
    p_cs.set_defaults(func=cmd_contact_sheet)

    p_xml = sub.add_parser("build-xml", help="Compile multi-track cut_plan.json into Premiere Pro 2026 FCP7 XML + SRT")
    p_xml.add_argument("work_dir")
    p_xml.add_argument("--plan", required=True, help="Path to cut_plan.json")
    p_xml.add_argument("--out", required=True, help="Output .xml path")
    p_xml.add_argument("--include-bins", action="store_true", default=True)
    p_xml.add_argument("--auto-snap-silence", action="store_true", help="Snap approximate V1 in/out points to exact 25ms RMS speech boundaries")
    p_xml.add_argument("--auto-place-bcam", action="store_true", help="Auto-place millisecond-synced B-Cam partner on V2 above V1 master clips")
    p_xml.set_defaults(func=cmd_build_xml)

    p_px = sub.add_parser("proxy", help="Generate clean NVENC short-GOP proxies (no LUT baked by default)")
    p_px.add_argument("work_dir")
    p_px.add_argument("--only-usable", action="store_true")
    p_px.add_argument("--height", type=int, default=720)
    p_px.add_argument("--preset", choices=["nvenc_h264_fast", "prores_proxy"], default="nvenc_h264_fast")
    p_px.add_argument("--out-dir", default="")
    p_px.add_argument("--overwrite", action="store_true")
    p_px.set_defaults(func=cmd_proxy)

    p_sil = sub.add_parser("cut-silence", help="Direct loudness silence/dead-air removal to Premiere Pro XML")
    p_sil.add_argument("target", help="Single video file or folder")
    p_sil.add_argument("--out", required=True, help="Output .xml path")
    p_sil.add_argument("--work-dir", default="")
    p_sil.add_argument("--threshold-db", type=float, default=-35.0)
    p_sil.add_argument("--min-silence-ms", type=int, default=450)
    p_sil.add_argument("--pad-ms", type=int, default=120)
    p_sil.set_defaults(func=cmd_cut_silence)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
