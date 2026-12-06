"""Zero-model audio analysis, GCC-PHAT multi-cam waveform sync & silence-boundary snapping.

Pure FFmpeg + NumPy FFT implementation (zero PyTorch, zero local AI models):
  - Voice-band energy detection (300Hz-3400Hz) to separate A-roll/pickups from B-roll
  - 25ms-precision speech/silence boundary map for Snap-to-Silence cut refinement
  - GCC-PHAT cross-correlation to lock A-Cam, B-Cam, and external recorders to millisecond precision
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .media_probe import FFMPEG_EXE


def decode_mono_pcm(video_path: str, sr: int = 8000, max_sec: Optional[float] = None) -> Optional[np.ndarray]:
    """Decode audio stream to float32 mono waveform in [-1, 1]."""
    cmd = [str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error", "-i", video_path]
    if max_sec is not None and max_sec > 0:
        cmd += ["-t", f"{max_sec:.2f}"]
    cmd += ["-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0 or len(proc.stdout) < 400:
        return None
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def analyze_audio_profile(
    video_path: str,
    *,
    sr: int = 8000,
    silence_db: float = -35.0,
    min_silence_sec: float = 0.40,
) -> Dict[str, Any]:
    """Compute 25ms speech/silence map, voice-band ratio, and mic quality score (SNR proxy)."""
    pcm = decode_mono_pcm(video_path, sr=sr)
    if pcm is None or pcm.size < int(sr * 0.2):
        return {
            "has_audio": False,
            "has_clear_voice": False,
            "speech_ratio": 0.0,
            "voice_band_ratio": 0.0,
            "snr_db": 0.0,
            "speech_segments": [],
        }

    dur = pcm.size / float(sr)
    win = int(sr * 0.025)  # 25ms precision
    n_win = pcm.size // win
    if n_win < 2:
        return {
            "has_audio": True,
            "has_clear_voice": False,
            "speech_ratio": 0.0,
            "voice_band_ratio": 0.0,
            "snr_db": 0.0,
            "speech_segments": [],
        }

    blocks = pcm[: n_win * win].reshape(n_win, win)
    rms = np.sqrt(np.mean(blocks * blocks, axis=1) + 1e-10)
    db = 20.0 * np.log10(rms)

    # Adaptive floor vs speech peak (handles quiet lav mics gracefully while rejecting pure hiss)
    p15_db = float(np.percentile(db, 15))
    p90_db = float(np.percentile(db, 90))
    snr_db = max(0.0, round(p90_db - p15_db, 1))
    eff_thresh = max(silence_db, min(-22.0, p15_db + 8.5))
    active = db >= eff_thresh

    raw_spans: List[Tuple[float, float]] = []
    s_idx: Optional[int] = None
    for i, act in enumerate(active):
        if act and s_idx is None:
            s_idx = i
        elif not act and s_idx is not None:
            raw_spans.append((s_idx * 0.025, i * 0.025))
            s_idx = None
    if s_idx is not None:
        raw_spans.append((s_idx * 0.025, min(dur, n_win * 0.025)))

    merged: List[List[float]] = []
    for s, e in raw_spans:
        if not merged or s - merged[-1][1] >= min_silence_sec:
            merged.append([s, e])
        else:
            merged[-1][1] = max(merged[-1][1], e)
    speech_segs = [[round(s, 3), round(e, 3)] for s, e in merged if e - s >= 0.20]
    speech_total = sum(e - s for s, e in speech_segs)
    speech_ratio = round(speech_total / max(dur, 0.01), 3)

    # Check spectral concentration in human voice band (300Hz - 3400Hz) on active samples
    voice_band_ratio = 0.0
    if speech_segs:
        chunks = []
        for s, e in speech_segs[:6]:
            i0, i1 = int(s * sr), int(e * sr)
            if i1 > i0:
                chunks.append(pcm[i0:min(i1, i0 + sr * 4)])
        if chunks:
            sample_seg = np.concatenate(chunks)
            n_fft = min(len(sample_seg), 16384)
            spec = np.abs(np.fft.rfft(sample_seg[:n_fft])) ** 2
            freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
            total_e = float(np.sum(spec)) + 1e-12
            voice_e = float(np.sum(spec[(freqs >= 300.0) & (freqs <= 3400.0)]))
            voice_band_ratio = round(voice_e / total_e, 3)

    # Heuristic: clear human dialogue/pickup has dynamic range (SNR >= 8dB), voice-band energy, and >= 0.5s speech
    has_clear_voice = bool(
        speech_total >= 0.5
        and p90_db >= -36.0
        and snr_db >= 7.5
        and voice_band_ratio >= 0.45
    )

    return {
        "has_audio": True,
        "has_clear_voice": has_clear_voice,
        "speech_ratio": speech_ratio,
        "voice_band_ratio": voice_band_ratio,
        "snr_db": snr_db,
        "peak_db": round(p90_db, 1),
        "speech_segments": speech_segs,
    }


def gcc_phat_offset(
    ref_pcm: np.ndarray,
    tgt_pcm: np.ndarray,
    sr: int = 8000,
) -> Tuple[float, float]:
    """Compute time offset between ref and tgt audio via band-limited GCC-PHAT cross-correlation.

    Returns (offset_sec, peak_zscore):
      - offset_sec > 0 means `tgt` started AFTER `ref` (i.e. ref_time = tgt_time + offset_sec)
      - offset_sec < 0 means `tgt` started BEFORE `ref`
      - peak_zscore >= 8.5 indicates a confident real acoustic lock (same recording session).
    """
    if ref_pcm.size < int(sr * 0.5) or tgt_pcm.size < int(sr * 0.5):
        return 0.0, 0.0

    a = ref_pcm.astype(np.float32, copy=False) - float(np.mean(ref_pcm))
    b = tgt_pcm.astype(np.float32, copy=False) - float(np.mean(tgt_pcm))
    std_a, std_b = float(np.std(a)), float(np.std(b))
    if std_a < 1e-6 or std_b < 1e-6:
        return 0.0, 0.0
    a = a / std_a
    b = b / std_b

    n_lin = a.size + b.size - 1
    n_fft = 1 << (n_lin - 1).bit_length()

    FA = np.fft.rfft(a, n=n_fft)
    FB = np.fft.rfft(b, n=n_fft)
    R = FA * np.conj(FB)

    # Apply voice-band mask strictly in the n_fft domain AFTER regularized PHAT whitening
    # so out-of-band zero-padding leakage is never amplified into false peaks.
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
    f_hi = min(3400.0, sr * 0.45)
    band = (freqs >= 300.0) & (freqs <= f_hi)
    if not np.any(band):
        return 0.0, 0.0

    mag = np.abs(R)
    reg = float(np.median(mag[band])) * 0.05 + 1e-8
    R_phat = np.zeros_like(R)
    R_phat[band] = R[band] / (mag[band] + reg)
    cc = np.fft.irfft(R_phat, n=n_fft)

    # Require meaningful overlap (at least 0.5s or 25% of shorter clip) to avoid edge-lag noise
    min_ov = min(int(sr * 0.5), min(a.size, b.size) // 4)
    max_pos = max(0, a.size - 1 - min_ov)
    max_neg = max(0, b.size - 1 - min_ov)
    pos_part = cc[: max_pos + 1]
    neg_part = cc[n_fft - max_neg :] if max_neg > 0 else np.empty(0, dtype=cc.dtype)
    valid = np.concatenate([neg_part, pos_part])
    if valid.size < 16:
        return 0.0, 0.0

    peak_idx = int(np.argmax(valid))
    peak_val = float(valid[peak_idx])

    # Mask +-50ms around peak to measure true background noise floor sigma
    half_win = int(sr * 0.05)
    lo = max(0, peak_idx - half_win)
    hi = min(len(valid), peak_idx + half_win)
    bg = np.concatenate([valid[:lo], valid[hi:]]) if (lo > 0 or hi < len(valid)) else valid
    bg_std = float(np.std(bg)) + 1e-9
    bg_mean = float(np.mean(bg))
    zscore = (peak_val - bg_mean) / bg_std

    lag_samples = peak_idx - max_neg
    offset_sec = lag_samples / float(sr)
    return round(offset_sec, 4), round(float(zscore), 2)


def sync_multicam_clips(
    clips: List[Dict[str, Any]],
    *,
    sr: int = 4000,
    max_sync_window_sec: float = 1200.0,
    min_zscore: float = 8.5,
) -> Dict[str, Any]:
    """Automatically cluster A/B multi-cam clips & external audio via GCC-PHAT waveform sync.

    Returns dict with:
      - sync_groups: list of synchronized multi-cam groups with exact millisecond offsets & master_audio_clip_id
      - pickups: single-camera dialogue/voice clips (同期补录 / 单机口播)
      - broll: visual-only / non-voice clips
    """
    voice_clips = []
    scratch_audio_clips = []
    silent_broll_clips = []
    for c in clips:
        ap = c.get("audio_profile") or {}
        if ap.get("has_clear_voice"):
            voice_clips.append(c)
        elif ap.get("has_audio") and float(c.get("duration") or 0.0) >= 1.5 and float(ap.get("peak_db", -99.0)) > -55.0:
            # Noisy/quiet camera scratch mic (common on distant B-Cams) OR ambient B-roll:
            # test against voice_clips via GCC-PHAT; unmatched clips stay in broll.
            scratch_audio_clips.append(c)
        else:
            silent_broll_clips.append(c)

    # Decode compact 4kHz PCM (up to 20 min window per clip -> ~19MB RAM, 0.25ms accuracy)
    pcms: Dict[str, np.ndarray] = {}
    decode_targets = list(voice_clips) + (list(scratch_audio_clips) if voice_clips else [])
    for c in decode_targets:
        arr = decode_mono_pcm(c["file_path"], sr=sr, max_sec=max_sync_window_sec)
        if arr is not None and arr.size >= int(sr * 0.5):
            pcms[c["clip_id"]] = arr

    v_ids = [c["clip_id"] for c in voice_clips if c["clip_id"] in pcms]
    s_ids = [c["clip_id"] for c in scratch_audio_clips if c["clip_id"] in pcms]
    by_id = {c["clip_id"]: c for c in clips}

    # Adjacency edges: (u, v, offset_v_relative_to_u, zscore)
    adj: Dict[str, List[Tuple[str, float, float]]] = {cid: [] for cid in (v_ids + s_ids)}
    for i in range(len(v_ids)):
        for j in range(i + 1, len(v_ids)):
            u, v = v_ids[i], v_ids[j]
            off_sec, z = gcc_phat_offset(pcms[u], pcms[v], sr=sr)
            if z >= min_zscore:
                adj[u].append((v, off_sec, z))
                adj[v].append((u, -off_sec, z))

    # Also match noisy/distant B-Cam scratch mics against voice_clips
    for u in v_ids:
        for s in s_ids:
            off_sec, z = gcc_phat_offset(pcms[u], pcms[s], sr=sr)
            if z >= min_zscore:
                adj[u].append((s, off_sec, z))
                adj[s].append((u, -off_sec, z))

    visited: set[str] = set()
    sync_groups: List[Dict[str, Any]] = []
    pickups: List[str] = []
    grp_no = 0

    for cid in v_ids:
        if cid in visited:
            continue
        # BFS connected component with cumulative offsets relative to seed clip
        comp: Dict[str, Tuple[float, float]] = {cid: (0.0, 99.0)}
        queue = [cid]
        visited.add(cid)
        while queue:
            cur = queue.pop(0)
            cur_off = comp[cur][0]
            for nxt, rel_off, z in adj[cur]:
                if nxt not in visited:
                    visited.add(nxt)
                    comp[nxt] = (round(cur_off + rel_off, 4), z)
                    queue.append(nxt)

        if len(comp) == 1:
            pickups.append(cid)
            continue

        grp_no += 1
        # Choose Master Audio clip: clean voice first, then highest SNR, then longest duration
        def _audio_quality(k: str) -> Tuple[int, float, float]:
            ap = by_id[k].get("audio_profile") or {}
            return (
                1 if ap.get("has_clear_voice") else 0,
                float(ap.get("snr_db") or 0.0),
                float(by_id[k].get("duration") or 0.0),
            )

        master_id = max(comp.keys(), key=_audio_quality)
        master_raw_off = comp[master_id][0]

        members = []
        for k, (raw_off, z) in comp.items():
            # offset_from_master: master_time = member_time + offset_from_master
            # So if B started 2.35s AFTER A(master), offset_from_master = +2.35s -> at master_time 5.0s, B is at 2.65s!
            rel_master = round(raw_off - master_raw_off, 4)
            c = by_id[k]
            members.append(
                {
                    "clip_id": k,
                    "file_name": c["file_name"],
                    "camera_model": c.get("camera_model") or c.get("card_name") or "",
                    "duration": c.get("duration", 0.0),
                    "is_master_audio": k == master_id,
                    "offset_from_master_sec": rel_master,
                    "sync_zscore": z,
                    "snr_db": (c.get("audio_profile") or {}).get("snr_db", 0.0),
                }
            )
        members.sort(key=lambda m: (not m["is_master_audio"], m["file_name"]))
        sync_groups.append(
            {
                "group_id": f"SyncGroup-{grp_no:02d}",
                "master_clip_id": master_id,
                "master_file_name": by_id[master_id]["file_name"],
                "members": members,
            }
        )

    unmatched_broll = [c["clip_id"] for c in silent_broll_clips] + [
        c["clip_id"] for c in scratch_audio_clips if c["clip_id"] not in visited
    ]
    return {
        "sync_groups": sync_groups,
        "pickups": pickups,
        "broll": unmatched_broll,
    }


def snap_range_to_silence(
    approx_in: float,
    approx_out: float,
    speech_segments: List[List[float]],
    duration: float,
    *,
    pad_before: float = 0.12,
    pad_after: float = 0.18,
    max_snap_sec: float = 1.8,
) -> Tuple[float, float]:
    """Snap approximate LLM audio timestamps to nearest exact 25ms RMS speech boundaries.

    Eliminates +-0.5-1.5s timestamp drift when an LLM listens directly to MP3 audio,
    preventing clipped first/last syllables in Premiere Pro XML cuts!
    """
    if not speech_segments:
        return max(0.0, round(approx_in, 3)), min(duration, round(approx_out, 3))

    starts = [float(s) for s, _ in speech_segments]
    ends = [float(e) for _, e in speech_segments]

    best_in = approx_in
    nearest_s = min(starts, key=lambda s: abs(s - approx_in))
    if abs(nearest_s - approx_in) <= max_snap_sec:
        best_in = max(0.0, nearest_s - pad_before)

    best_out = approx_out
    nearest_e = min(ends, key=lambda e: abs(e - approx_out))
    if abs(nearest_e - approx_out) <= max_snap_sec:
        best_out = min(duration, nearest_e + pad_after)

    if best_out - best_in < 0.2:
        return max(0.0, round(approx_in, 3)), min(duration, round(approx_out, 3))
    return round(best_in, 3), round(best_out, 3)


def export_compact_mp3(video_path: str, out_mp3: Path, bitrate: str = "32k") -> Path:
    """Export 1:1 exact-duration mono MP3 for lightweight agent audio listening (no trimming!)."""
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error", "-y",
        "-i", video_path, "-vn", "-ac", "1", "-ar", "16000",
        "-c:a", "libmp3lame", "-b:a", bitrate, str(out_mp3),
    ]
    proc = subprocess.run(
        cmd, capture_output=True, timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0 or not out_mp3.is_file():
        raise RuntimeError(f"MP3 extract failed for {video_path}: {proc.stderr.decode('utf-8', errors='replace')[:200]}")
    return out_mp3
