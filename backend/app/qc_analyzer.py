"""Log-aware Quality Control (QC), motion/shake analysis, Rec.709 sprite & waveform engine."""
from __future__ import annotations

import logging
import math
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np

from .config import FFMPEG_EXE, LOG_PROFILES, SPRITES_DIR, THUMBS_DIR
from .database import (
    get_clip,
    now_ts,
    replace_keyframes,
    replace_segments,
    update_clip_fields,
)
from .lut_engine import apply_lut_to_rgb, default_lut_for_profile

logger = logging.getLogger(__name__)


def _decode_sampled_frames(
    file_path: str,
    duration: float,
    width: int,
    height: int,
    target_w: int = 480,
) -> Tuple[List[Tuple[float, np.ndarray]], int, int]:
    """Decode sampled RGB frames via FFmpeg (tries RTX NVDEC first, falls back cleanly to CPU)."""
    if duration <= 0.1:
        duration = 1.0

    # Adaptive sampling FPS: enough resolution for shake/focus/scene detection, fast on huge files
    if duration <= 12.0:
        sample_fps = 2.5
    elif duration <= 45.0:
        sample_fps = 1.5
    elif duration <= 180.0:
        sample_fps = 1.0
    else:
        sample_fps = max(0.2, min(0.8, 160.0 / duration))

    aspect = (width / height) if (width > 0 and height > 0) else (16.0 / 9.0)
    out_w = target_w
    out_h = max(64, int(round(out_w / aspect / 2.0)) * 2)

    vf = f"fps={sample_fps:.4f},scale={out_w}:{out_h}:flags=fast_bilinear"

    def _run(use_cuda: bool) -> bytes:
        cmd = [str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error"]
        if use_cuda:
            cmd += ["-hwaccel", "cuda"]
        cmd += [
            "-i",
            file_path,
            "-an",
            "-sn",
            "-dn",
            "-vf",
            vf,
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=180,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or not proc.stdout:
            return b""
        return proc.stdout

    raw = _run(use_cuda=True)
    if not raw:
        raw = _run(use_cuda=False)
    if not raw:
        return [], out_w, out_h

    frame_bytes = out_w * out_h * 3
    n_frames = len(raw) // frame_bytes
    if n_frames <= 0:
        return [], out_w, out_h

    arr = np.frombuffer(raw[: n_frames * frame_bytes], dtype=np.uint8).reshape((n_frames, out_h, out_w, 3))
    dt = 1.0 / sample_fps
    frames: List[Tuple[float, np.ndarray]] = []
    for i in range(n_frames):
        ts = min(duration, i * dt + dt * 0.25)
        frames.append((round(ts, 3), arr[i].copy()))
    return frames, out_w, out_h


def _extract_audio_waveform(
    file_path: str,
    duration: float,
    num_bins: int = 160,
    silence_db: float = -36.0,
    min_silence_sec: float = 0.6,
) -> Tuple[List[float], List[Dict[str, Any]]]:
    """Extract compact normalized waveform peaks and coarse silence intervals."""
    if duration <= 0.1:
        return [], []
    sr = 8000
    cmd = [
        str(FFMPEG_EXE),
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        file_path,
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sr),
        "-f",
        "s16le",
        "-",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or len(proc.stdout) < 400:
            return [], []
        samples = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    except Exception as exc:
        logger.debug("Waveform extract skipped for %s: %s", file_path, exc)
        return [], []

    n = len(samples)
    if n == 0:
        return [], []

    # 1. Visual waveform peaks
    bin_size = max(1, n // num_bins)
    trimmed = samples[: (n // bin_size) * bin_size].reshape(-1, bin_size)
    peaks = np.sqrt(np.mean(trimmed * trimmed, axis=1))
    max_p = float(np.max(peaks)) if peaks.size else 1.0
    if max_p < 1e-5:
        waveform = [0.0] * len(peaks)
    else:
        waveform = [round(float(min(1.0, p / max(max_p, 0.05))), 3) for p in peaks[:num_bins]]

    # 2. Coarse silence detection at 50ms windows
    win = int(sr * 0.05)  # 50ms
    n_win = n // win
    if n_win < 2:
        return waveform, []
    blocks = samples[: n_win * win].reshape(n_win, win)
    rms = np.sqrt(np.mean(blocks * blocks, axis=1) + 1e-10)
    db = 20.0 * np.log10(rms)
    is_silent = db < silence_db

    silence_segs: List[Dict[str, Any]] = []
    start_idx: Optional[int] = None
    for idx, sil in enumerate(is_silent):
        if sil and start_idx is None:
            start_idx = idx
        elif not sil and start_idx is not None:
            s_sec = start_idx * 0.05
            e_sec = idx * 0.05
            if e_sec - s_sec >= min_silence_sec:
                silence_segs.append(
                    {
                        "seg_type": "silence",
                        "start_sec": round(s_sec, 3),
                        "end_sec": round(e_sec, 3),
                        "label": "静音停顿",
                        "reason": f"<{silence_db:.0f}dB 静音",
                        "score": 10.0,
                        "included": False,
                        "track_hint": "V3",
                    }
                )
            start_idx = None
    if start_idx is not None:
        s_sec = start_idx * 0.05
        e_sec = n_win * 0.05
        if e_sec - s_sec >= min_silence_sec:
            silence_segs.append(
                {
                    "seg_type": "silence",
                    "start_sec": round(s_sec, 3),
                    "end_sec": round(e_sec, 3),
                    "label": "静音停顿",
                    "reason": f"<{silence_db:.0f}dB 静音",
                    "score": 10.0,
                    "included": False,
                    "track_hint": "V3",
                }
            )
    return waveform, silence_segs


def _check_log_pixel_signature(frames: List[Tuple[float, np.ndarray]]) -> bool:
    """Detect whether un-tagged footage exhibits classic flat Log pixel characteristics."""
    if not frames:
        return False
    sample_indices = np.linspace(0, len(frames) - 1, min(5, len(frames)), dtype=int)
    log_votes = 0
    for idx in sample_indices:
        rgb = frames[int(idx)][1]
        luma = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
        p02 = float(np.percentile(luma, 2)) / 2.55
        p98 = float(np.percentile(luma, 98)) / 2.55
        std_ire = float(np.std(luma)) / 2.55
        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
        sat_mean = float(np.mean(hsv[..., 1])) / 255.0
        # Classic Log signature: lifted blacks (>6% IRE), compressed highlights (<94%), low contrast & low saturation
        if p02 >= 5.5 and p98 <= 94.0 and std_ire <= 21.0 and sat_mean <= 0.26:
            log_votes += 1
    return log_votes >= max(1, len(sample_indices) // 2 + 1)


def _compute_sharpness(rgb_709: np.ndarray) -> float:
    """Sharpness score (0..100) computed on Rec.709-restored luminance using Laplacian + Tenengrad."""
    gray = cv2.cvtColor(rgb_709, cv2.COLOR_RGB2GRAY).astype(np.float32)
    # Focus weight slightly higher on center 70% (where subject usually lives)
    h, w = gray.shape
    y0, y1 = int(h * 0.12), int(h * 0.88)
    x0, x1 = int(w * 0.12), int(w * 0.88)
    roi = gray[y0:y1, x0:x1]

    lap_var = float(cv2.Laplacian(roi, cv2.CV_32F).var())
    gx = cv2.Sobel(roi, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(roi, cv2.CV_32F, 0, 1, ksize=3)
    tenengrad = float(np.mean(gx * gx + gy * gy))

    # Calibrated log scaling for 480px width:
    # Heavily blurred -> lap_var < 25, tenengrad < 400 -> score < 28
    # Soft -> lap_var 30..90 -> score 35..60
    # Crisp/sharp -> lap_var 120..900+ -> score 65..98
    lap_score = min(100.0, 20.0 * math.log1p(max(0.0, lap_var) / 6.0))
    ten_score = min(100.0, 16.5 * math.log1p(max(0.0, tenengrad) / 90.0))
    return round(min(100.0, 0.55 * lap_score + 0.45 * ten_score), 1)


def _compute_motion_between(prev_gray: np.ndarray, curr_gray: np.ndarray) -> Tuple[float, float, float]:
    """Return (dx, dy, total_shift_ratio) using phase correlation + frame diff."""
    h, w = prev_gray.shape
    try:
        (dx, dy), response = cv2.phaseCorrelate(prev_gray, curr_gray)
    except Exception:
        dx, dy, response = 0.0, 0.0, 0.0

    # Normalize displacement relative to frame diagonal
    diag = math.hypot(w, h)
    shift_pct = (math.hypot(dx, dy) / max(diag, 1.0)) * 100.0
    # If phaseCorrelate loses lock (whip-pan / drastic cut), response drops sharply
    if response < 0.12:
        diff_val = float(np.mean(np.abs(curr_gray - prev_gray))) / 255.0
        if diff_val > 0.14:
            shift_pct = max(shift_pct, diff_val * 55.0)
    return float(dx), float(dy), float(shift_pct)


def _save_sprite_sheet(
    clip_id: str,
    frames_709: List[np.ndarray],
    cols: int = 5,
    rows: int = 4,
    tile_w: int = 288,
) -> Tuple[str, int, int]:
    """Generate a Rec.709-restored hover-scrub sprite sheet (cols x rows grid)."""
    if not frames_709:
        return "", cols, rows
    n_slots = cols * rows
    indices = np.linspace(0, len(frames_709) - 1, n_slots, dtype=int)
    h0, w0 = frames_709[0].shape[:2]
    tile_h = max(48, int(round(tile_w * (h0 / max(w0, 1)) / 2.0)) * 2)

    canvas = np.zeros((rows * tile_h, cols * tile_w, 3), dtype=np.uint8)
    for slot, fidx in enumerate(indices):
        r = slot // cols
        c = slot % cols
        resized = cv2.resize(frames_709[int(fidx)], (tile_w, tile_h), interpolation=cv2.INTER_AREA)
        canvas[r * tile_h : (r + 1) * tile_h, c * tile_w : (c + 1) * tile_w] = resized

    out_path = SPRITES_DIR / f"{clip_id}.jpg"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    bgr = cv2.cvtColor(canvas, cv2.COLOR_RGB2BGR)
    ok, buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    if not ok:
        raise RuntimeError(f"Failed encoding sprite JPEG for {clip_id}")
    out_path.write_bytes(buf.tobytes())
    return str(out_path), cols, rows


def _save_jpeg(rgb: np.ndarray, path: Path, quality: int = 86, max_w: int = 640) -> str:
    h, w = rgb.shape[:2]
    if w > max_w:
        nh = max(32, int(round(h * (max_w / w))))
        rgb = cv2.resize(rgb, (max_w, nh), interpolation=cv2.INTER_AREA)
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise RuntimeError(f"Failed encoding JPEG: {path}")
    path.write_bytes(buf.tobytes())
    return str(path)


def analyze_single_clip(clip_id: str) -> Optional[Dict[str, Any]]:
    """Run full Log-aware QC, sprite sheet, keyframes, waveform, and segment tagging for a clip."""
    clip = get_clip(clip_id)
    if not clip:
        return None
    file_path = clip["file_path"]
    if not Path(file_path).is_file():
        return None

    duration = float(clip.get("duration") or 0.0)
    width = int(clip.get("width") or 1920)
    height = int(clip.get("height") or 1080)
    log_profile = clip.get("log_profile") or "Rec.709 (标准色彩)"
    log_conf = float(clip.get("log_confidence") or 0.5)
    assigned_lut = clip.get("assigned_lut") or default_lut_for_profile(log_profile)

    # 1. Decode sampled frames (original untampered Log pixels)
    sampled, _, _ = _decode_sampled_frames(file_path, duration, width, height, target_w=480)
    if not sampled:
        update_clip_fields(
            clip_id,
            {
                "tier": "REJECT",
                "clip_issues": ["无法解码/损坏文件"],
                "analyzed_at": now_ts(),
            },
        )
        return get_clip(clip_id)

    # 2. Refine Log profile via pixel distribution if metadata was uncertain
    if log_conf < 0.72 and log_profile == "Rec.709 (标准色彩)":
        if _check_log_pixel_signature(sampled):
            make = (clip.get("camera_make") or "").lower()
            if "sony" in make:
                log_profile = "Sony S-Log3 / S-Gamut3.Cine"
            elif "canon" in make:
                log_profile = "Canon C-Log3"
            elif "panasonic" in make:
                log_profile = "Panasonic V-Log"
            elif "dji" in make:
                log_profile = "DJI D-Log M"
            elif "apple" in make:
                log_profile = "Apple Log"
            elif "fuji" in make:
                log_profile = "Fujifilm F-Log2"
            else:
                log_profile = "Generic Log (通用灰片)"
            log_conf = 0.80
            assigned_lut = default_lut_for_profile(log_profile)

    spec = LOG_PROFILES.get(log_profile, LOG_PROFILES["Rec.709 (标准色彩)"])
    mid_ire = float(spec["mid_gray_ire"])
    black_ire = float(spec["black_floor_ire"])
    clip_ire = float(spec["clip_ire"])

    # 3. Per-frame Log Exposure Telemetry + Rec.709 Sharpness + Motion/Shake + Scene Cuts
    frames_709: List[np.ndarray] = []
    timeline_points: List[Dict[str, Any]] = []
    prev_gray: Optional[np.ndarray] = None
    prev_hist: Optional[np.ndarray] = None
    prev_vec = (0.0, 0.0)
    scene_cuts: List[float] = []

    for idx, (ts, rgb_raw) in enumerate(sampled):
        # Native Log exposure telemetry
        luma_raw = 0.2126 * rgb_raw[..., 0] + 0.7152 * rgb_raw[..., 1] + 0.0722 * rgb_raw[..., 2]
        luma_ire = luma_raw / 2.55
        mean_ire = float(np.mean(luma_ire))
        p95_ire = float(np.percentile(luma_ire, 95))
        highlight_clip_pct = float(np.mean(luma_ire >= clip_ire)) * 100.0
        shadow_crush_pct = float(np.mean(luma_ire <= (black_ire + 2.0))) * 100.0

        # Apply clip's 3D .cube LUT to obtain Rec.709 frame for visual analysis & previews
        rgb_709 = apply_lut_to_rgb(rgb_raw, assigned_lut) if assigned_lut else rgb_raw
        frames_709.append(rgb_709)

        sharp = _compute_sharpness(rgb_709)

        # Exposure score (0..100), calibrated for Log vs Rec.709
        exp_penalty = 0.0
        if highlight_clip_pct > 12.0:
            exp_penalty += min(60.0, (highlight_clip_pct - 12.0) * 1.4)
        if shadow_crush_pct > 45.0 and mean_ire < (black_ire + 12.0):
            exp_penalty += min(55.0, (shadow_crush_pct - 45.0) * 1.2)
        if mean_ire < (black_ire + 4.0) or p95_ire < (black_ire + 10.0):
            exp_penalty = 85.0  # lens cap / black frame
        # Mild penalty if far from healthy Log dynamic range center
        if abs(mean_ire - mid_ire) > 30.0:
            exp_penalty += min(25.0, (abs(mean_ire - mid_ire) - 30.0) * 0.8)
        exp_score = round(max(5.0, 100.0 - exp_penalty), 1)

        # Motion & Shake (second derivative jitter distinguishes smooth pan from violent shake!)
        gray_f = cv2.cvtColor(rgb_709, cv2.COLOR_RGB2GRAY).astype(np.float32)
        hsv = cv2.cvtColor(rgb_709, cv2.COLOR_RGB2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
        cv2.normalize(hist, hist)

        motion_mag = 0.0
        jitter_mag = 0.0
        is_cut = False
        if prev_gray is not None:
            dx, dy, shift_pct = _compute_motion_between(prev_gray, gray_f)
            motion_mag = shift_pct
            # Acceleration / direction reversal relative to frame diagonal
            diag = math.hypot(gray_f.shape[1], gray_f.shape[0])
            accel_pct = (math.hypot(dx - prev_vec[0], dy - prev_vec[1]) / max(diag, 1.0)) * 100.0
            jitter_mag = accel_pct
            prev_vec = (dx, dy)

            # Hard scene cut detection via histogram Bhattacharyya distance
            hist_dist = float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA))
            if hist_dist > 0.48 and sharp >= 45.0 and (not scene_cuts or ts - scene_cuts[-1] > 1.2):
                is_cut = True
                scene_cuts.append(ts)
                jitter_mag = 0.0  # Don't falsely call a clean hard cut "camera shake"
        prev_gray = gray_f
        prev_hist = hist

        # Stability score (100 = rock solid, <45 = violent shake/whip-pan)
        stab_penalty = max(0.0, (jitter_mag - 1.8) * 6.5) + max(0.0, (motion_mag - 8.0) * 2.5)
        stab_score = round(max(5.0, min(100.0, 100.0 - stab_penalty)), 1)

        # Per-frame flag
        flags: List[str] = []
        if mean_ire < (black_ire + 4.5) and p95_ire < (black_ire + 12.0):
            flags.append("black")
        if sharp < 34.0:
            flags.append("blur")
        if stab_score < 48.0:
            flags.append("shake")
        if highlight_clip_pct > 25.0:
            flags.append("overexposed")
        if shadow_crush_pct > 65.0 and mean_ire < (black_ire + 10.0):
            flags.append("underexposed")

        frame_overall = round(0.42 * sharp + 0.35 * stab_score + 0.23 * exp_score, 1)
        status = "bad" if flags else ("warn" if frame_overall < 60.0 else "good")

        timeline_points.append(
            {
                "t": ts,
                "sharpness": sharp,
                "stability": stab_score,
                "exposure": exp_score,
                "overall": frame_overall,
                "luma_ire": round(mean_ire, 1),
                "clip_pct": round(highlight_clip_pct, 1),
                "crush_pct": round(shadow_crush_pct, 1),
                "motion": round(motion_mag, 2),
                "jitter": round(jitter_mag, 2),
                "status": status,
                "flags": flags,
                "cut": is_cut,
            }
        )

    # 4. Aggregate clip-level scores (weighted toward best 70% so brief head/tail camera bump doesn't kill a great clip!)
    sharp_vals = [p["sharpness"] for p in timeline_points]
    stab_vals = [p["stability"] for p in timeline_points]
    exp_vals = [p["exposure"] for p in timeline_points]

    def _robust_mean(vals: List[float]) -> float:
        if not vals:
            return 0.0
        s = sorted(vals)
        # Drop worst 15% head/tail transient bumps when computing clip core quality
        cut_n = max(0, int(len(s) * 0.15))
        core = s[cut_n:] if len(s) > 4 else s
        return round(float(np.mean(core)), 1)

    sharp_clip = _robust_mean(sharp_vals)
    stab_clip = _robust_mean(stab_vals)
    exp_clip = _robust_mean(exp_vals)
    overall_clip = round(0.42 * sharp_clip + 0.35 * stab_clip + 0.23 * exp_clip, 1)

    # Identify dominant clip-level issues
    issues: List[str] = []
    bad_ratio = sum(1 for p in timeline_points if p["status"] == "bad") / max(1, len(timeline_points))
    blur_ratio = sum(1 for p in timeline_points if "blur" in p["flags"]) / max(1, len(timeline_points))
    shake_ratio = sum(1 for p in timeline_points if "shake" in p["flags"]) / max(1, len(timeline_points))
    over_ratio = sum(1 for p in timeline_points if "overexposed" in p["flags"]) / max(1, len(timeline_points))
    under_ratio = sum(1 for p in timeline_points if ("underexposed" in p["flags"] or "black" in p["flags"])) / max(1, len(timeline_points))

    if blur_ratio >= 0.45 or sharp_clip < 36.0:
        issues.append("失焦模糊")
    if shake_ratio >= 0.35 or stab_clip < 52.0:
        issues.append("剧烈抖动")
    if over_ratio >= 0.35:
        issues.append("高光过曝")
    if under_ratio >= 0.45:
        issues.append("欠曝/黑屏")
    if duration < 1.2:
        issues.append("过短素材")

    # Quality Tiering (A / B / C / REJECT)
    if clip.get("camera_flag") == "NG" or (bad_ratio >= 0.72) or (overall_clip < 42.0) or ("欠曝/黑屏" in issues and under_ratio > 0.75):
        tier = "REJECT"
    elif overall_clip >= 74.0 and not issues:
        tier = "A"
    elif overall_clip >= 56.0 and len(issues) <= 1:
        tier = "B"
    else:
        tier = "C"

    # Boost if Sony camera operator explicitly hit OK/ShotMark on set
    if clip.get("camera_flag") == "OK" and tier in ("B", "C"):
        tier = "A"

    # 5. Build Usable / Junk Segments for Premiere Pro Selects & Pancake Timelines
    dt_step = (duration / max(1, len(timeline_points))) if duration > 0 else 0.5
    qc_segments: List[Dict[str, Any]] = []
    cur_kind: Optional[str] = None
    cur_start = 0.0
    cur_reasons: List[str] = []
    cur_scores: List[float] = []

    def _flush_seg(end_t: float):
        if cur_kind is None:
            return
        e = min(duration, max(cur_start + 0.1, end_t))
        if e - cur_start < 0.25:
            return
        avg_sc = round(float(np.mean(cur_scores)), 1) if cur_scores else 50.0
        if cur_kind == "junk":
            reason_map = {
                "blur": "失焦",
                "shake": "抖动/甩镜",
                "overexposed": "过曝",
                "underexposed": "欠曝",
                "black": "黑屏",
            }
            uniq = list(dict.fromkeys(reason_map.get(r, r) for r in cur_reasons))
            qc_segments.append(
                {
                    "seg_type": "junk",
                    "start_sec": round(cur_start, 3),
                    "end_sec": round(e, 3),
                    "label": "废段:" + "/".join(uniq[:2]),
                    "reason": "、".join(uniq),
                    "score": avg_sc,
                    "included": False,
                    "track_hint": "V3",
                }
            )
        else:
            qc_segments.append(
                {
                    "seg_type": "usable",
                    "start_sec": round(cur_start, 3),
                    "end_sec": round(e, 3),
                    "label": "稳定清晰" if avg_sc >= 72.0 else "可用片段",
                    "reason": f"综合分 {avg_sc}",
                    "score": avg_sc,
                    "included": True,
                    "track_hint": "V2" if avg_sc >= 82.0 else "V1",
                }
            )

    for i, pt in enumerate(timeline_points):
        kind = "junk" if pt["status"] == "bad" else "usable"
        seg_t = max(0.0, pt["t"] - dt_step * 0.25)
        if cur_kind is None:
            cur_kind = kind
            cur_start = 0.0
            cur_reasons = list(pt["flags"])
            cur_scores = [pt["overall"]]
        elif kind != cur_kind or pt["cut"]:
            _flush_seg(seg_t)
            cur_kind = kind
            cur_start = seg_t
            cur_reasons = list(pt["flags"])
            cur_scores = [pt["overall"]]
        else:
            cur_reasons.extend(pt["flags"])
            cur_scores.append(pt["overall"])
    _flush_seg(duration)

    # Also record hard scene-cut segments if any cuts were found
    if scene_cuts:
        bounds = [0.0] + scene_cuts + [duration]
        for s_idx in range(len(bounds) - 1):
            s0, s1 = bounds[s_idx], bounds[s_idx + 1]
            if s1 - s0 >= 0.4:
                qc_segments.append(
                    {
                        "seg_type": "scene",
                        "start_sec": round(s0, 3),
                        "end_sec": round(s1, 3),
                        "label": f"镜头 #{s_idx + 1}",
                        "reason": "自动场景切分",
                        "score": overall_clip,
                        "included": True,
                        "track_hint": "V1",
                    }
                )

    # 6. Hero Thumbnail (sharpest non-black Rec.709 frame) & Hover Sprite Sheet
    best_idx = max(
        range(len(timeline_points)),
        key=lambda i: timeline_points[i]["overall"] - (50.0 if "black" in timeline_points[i]["flags"] else 0.0),
    )
    thumb_path = _save_jpeg(frames_709[best_idx], THUMBS_DIR / f"{clip_id}.jpg", quality=86, max_w=640)
    sprite_path, sp_cols, sp_rows = _save_sprite_sheet(clip_id, frames_709, cols=5, rows=4, tile_w=288)

    # 7. Save 3..10 Representative Rec.709 Keyframes for SigLIP 2 AI Search
    n_kf = max(3, min(10, int(round(duration / 4.0)) + 2))
    kf_indices = sorted(set(int(i) for i in np.linspace(0, len(frames_709) - 1, min(n_kf, len(frames_709)))))
    # Always include hero frame
    if best_idx not in kf_indices:
        kf_indices.append(best_idx)
        kf_indices.sort()

    kf_rows: List[Dict[str, Any]] = []
    for k_num, fidx in enumerate(kf_indices):
        pt = timeline_points[fidx]
        kf_img_path = _save_jpeg(
            frames_709[fidx],
            THUMBS_DIR / f"kf_{clip_id}_{k_num:02d}.jpg",
            quality=85,
            max_w=512,
        )
        kf_rows.append(
            {
                "timestamp_sec": pt["t"],
                "image_path": kf_img_path,
                "sharpness": pt["sharpness"],
                "luma_mean": pt["luma_ire"],
                "highlight_clip_pct": pt["clip_pct"],
                "shadow_crush_pct": pt["crush_pct"],
                "motion_mag": pt["motion"],
                "embedding": None,
            }
        )

    # 8. Audio Waveform & Coarse Silence Segments
    waveform, silence_segs = _extract_audio_waveform(file_path, duration)
    if clip.get("audio_channels", 0) > 0 and waveform and max(waveform) < 0.01:
        issues.append("音频近乎静音")

    replace_segments(clip_id, ["usable", "junk", "scene", "silence"], qc_segments + silence_segs)
    replace_keyframes(clip_id, kf_rows)

    updated = update_clip_fields(
        clip_id,
        {
            "log_profile": log_profile,
            "log_confidence": log_conf,
            "assigned_lut": assigned_lut,
            "tier": tier,
            "is_rejected": tier == "REJECT",
            "sharpness_score": sharp_clip,
            "stability_score": stab_clip,
            "exposure_score": exp_clip,
            "overall_score": overall_clip,
            "clip_issues": issues,
            "thumb_path": thumb_path,
            "sprite_path": sprite_path,
            "sprite_cols": sp_cols,
            "sprite_rows": sp_rows,
            "waveform": waveform,
            "qc_timeline": timeline_points,
            "analyzed_at": now_ts(),
        },
    )
    return updated


def regenerate_clip_previews_for_lut(clip_id: str, new_lut: str) -> Optional[Dict[str, Any]]:
    """Fast re-render of clip thumbnail, sprite, and keyframes when the user switches LUT."""
    update_clip_fields(clip_id, {"assigned_lut": new_lut})
    return analyze_single_clip(clip_id)
