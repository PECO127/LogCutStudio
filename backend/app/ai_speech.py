"""Faster-Whisper CUDA transcription, speech search & auto-silence cutter (8GB+ VRAM friendly)."""
from __future__ import annotations

import gc
import logging
import os
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from .config import CACHE_DIR, FFMPEG_EXE, MODELS_DIR, WHISPER_DEFAULT_MODEL, configure_e_drive_env
from .database import (
    get_clip,
    list_transcripts,
    now_ts,
    replace_segments,
    replace_transcripts,
    update_clip_fields,
)

logger = logging.getLogger(__name__)

_WHISPER_LOCK = threading.Lock()
_WHISPER_MODELS: Dict[str, Any] = {}
_WHISPER_DEVICE_USED = "unknown"


def _add_torch_cuda_dll_dirs() -> None:
    """Ensure PyTorch's bundled CUDA 12.8 / cuDNN DLLs are visible to CTranslate2 on Windows."""
    try:
        import torch

        torch_lib = Path(torch.__file__).resolve().parent / "lib"
        if torch_lib.is_dir():
            os.environ["PATH"] = str(torch_lib) + os.pathsep + os.environ.get("PATH", "")
            if hasattr(os, "add_dll_directory"):
                os.add_dll_directory(str(torch_lib))
    except Exception:
        pass


def unload_whisper() -> bool:
    """Release loaded Faster-Whisper models from GPU VRAM."""
    global _WHISPER_DEVICE_USED
    with _WHISPER_LOCK:
        was_loaded = bool(_WHISPER_MODELS)
        _WHISPER_MODELS.clear()
    if was_loaded:
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass
        logger.info("Unloaded Faster-Whisper from GPU VRAM.")
    return was_loaded


def _load_whisper(model_size: str = WHISPER_DEFAULT_MODEL):
    global _WHISPER_DEVICE_USED
    with _WHISPER_LOCK:
        if model_size in _WHISPER_MODELS:
            return _WHISPER_MODELS[model_size]

        # Ensure SigLIP 2 isn't occupying VRAM at the same time (critical for 8GB RTX 5060!)
        try:
            from .ai_vision import unload_siglip

            unload_siglip()
        except Exception:
            pass

        # Unload any previously cached different Whisper size to keep VRAM tight
        if _WHISPER_MODELS:
            _WHISPER_MODELS.clear()
            gc.collect()

        configure_e_drive_env()
        _add_torch_cuda_dll_dirs()
        from faster_whisper import WhisperModel
        import torch

        download_root = str(MODELS_DIR / "whisper")
        Path(download_root).mkdir(parents=True, exist_ok=True)

        cuda_ok = torch.cuda.is_available()
        model = None
        if cuda_ok:
            total_vram_gb = 0.0
            try:
                _, total_b = torch.cuda.mem_get_info(0)
                total_vram_gb = total_b / (1024**3)
            except Exception:
                pass
            # On <=8GB cards (RTX 5060), prefer int8_float16 for medium/large models to halve VRAM footprint!
            if total_vram_gb > 0 and total_vram_gb <= 9.5 and model_size in ("medium", "large-v3-turbo", "large-v3"):
                compute_order = ("int8_float16", "float16", "int8")
            else:
                compute_order = ("float16", "int8_float16", "float32")

            for compute_type in compute_order:
                try:
                    logger.info("Loading faster-whisper '%s' on CUDA (%s)...", model_size, compute_type)
                    m = WhisperModel(
                        model_size,
                        device="cuda",
                        compute_type=compute_type,
                        download_root=download_root,
                    )
                    _WHISPER_DEVICE_USED = f"cuda ({compute_type})"
                    model = m
                    break
                except Exception as exc:
                    logger.warning("faster-whisper CUDA (%s) failed: %s", compute_type, exc)

        if model is None:
            logger.info("Loading faster-whisper '%s' on CPU (int8)...", model_size)
            model = WhisperModel(
                model_size,
                device="cpu",
                compute_type="int8",
                cpu_threads=8,
                download_root=download_root,
            )
            _WHISPER_DEVICE_USED = "cpu (int8)"

        _WHISPER_MODELS[model_size] = model
        return model


def get_whisper_status() -> Dict[str, Any]:
    return {
        "loaded_models": list(_WHISPER_MODELS.keys()),
        "default_model": WHISPER_DEFAULT_MODEL,
        "device": _WHISPER_DEVICE_USED,
    }


def _extract_pcm_16k(video_path: str) -> Optional[np.ndarray]:
    """Decode audio directly into 16kHz mono float32 NumPy array via FFmpeg (zero temp file, PyAV-free)."""
    cmd = [
        str(FFMPEG_EXE),
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        video_path,
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "s16le",
        "-",
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        timeout=180,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0 or len(proc.stdout) < 1600:
        return None
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe_clip(
    clip_id: str,
    model_size: str = WHISPER_DEFAULT_MODEL,
    language: Optional[str] = None,
) -> Dict[str, Any]:
    """Transcribe a clip's audio with word-level timestamps & VAD, saving to SQLite."""
    clip = get_clip(clip_id)
    if not clip:
        raise ValueError(f"Clip not found: {clip_id}")
    if int(clip.get("audio_channels") or 0) == 0:
        replace_transcripts(clip_id, [])
        update_clip_fields(clip_id, {"transcribed_at": now_ts()})
        return {"clip_id": clip_id, "segments": 0, "language": ""}

    audio_np = _extract_pcm_16k(clip["file_path"])
    if audio_np is None or audio_np.size < 800:
        replace_transcripts(clip_id, [])
        update_clip_fields(clip_id, {"transcribed_at": now_ts()})
        return {"clip_id": clip_id, "segments": 0, "language": ""}

    model = _load_whisper(model_size)
    kwargs: Dict[str, Any] = {
        "beam_size": 5,
        "vad_filter": True,
        "vad_parameters": {"min_silence_duration_ms": 400},
        "word_timestamps": True,
        "condition_on_previous_text": True,
    }
    if language and language != "auto":
        kwargs["language"] = language

    try:
        segs_iter, info = model.transcribe(audio_np, **kwargs)
        seg_list = list(segs_iter)
    except Exception as cuda_exc:
        # If CUDA cuDNN runtime fails at inference time (e.g. missing cublas/cudnn dll on sm_120),
        # transparently fall back to fast 8-thread Ryzen 9850X3D CPU int8!
        logger.warning("Whisper GPU transcribe error (%s), falling back to CPU int8...", cuda_exc)
        from faster_whisper import WhisperModel

        global _WHISPER_DEVICE_USED
        cpu_model = WhisperModel(
            model_size,
            device="cpu",
            compute_type="int8",
            cpu_threads=8,
            download_root=str(MODELS_DIR / "whisper"),
        )
        _WHISPER_MODELS[model_size] = cpu_model
        _WHISPER_DEVICE_USED = "cpu (int8 fallback)"
        segs_iter, info = cpu_model.transcribe(audio_np, **kwargs)
        seg_list = list(segs_iter)

    detected_lang = getattr(info, "language", "zh") or "zh"
    items: List[Dict[str, Any]] = []
    speech_segs: List[Dict[str, Any]] = []
    for s in seg_list:
        text = (s.text or "").strip()
        if not text:
            continue
        words = []
        if getattr(s, "words", None):
            for w in s.words:
                words.append(
                    {
                        "w": (w.word or "").strip(),
                        "s": round(float(w.start), 3),
                        "e": round(float(w.end), 3),
                        "p": round(float(getattr(w, "probability", 1.0)), 3),
                    }
                )
        conf = round(float(np.exp(max(-5.0, float(getattr(s, "avg_logprob", -0.3))))), 3)
        items.append(
            {
                "start_sec": round(float(s.start), 3),
                "end_sec": round(float(s.end), 3),
                "text": text,
                "words": words,
                "language": detected_lang,
                "confidence": conf,
                "included": True,
            }
        )
        speech_segs.append(
            {
                "seg_type": "speech",
                "start_sec": round(float(s.start), 3),
                "end_sec": round(float(s.end), 3),
                "label": text[:28],
                "reason": "语音识别片段",
                "score": round(conf * 100.0, 1),
                "included": True,
                "track_hint": "V1",
            }
        )

    replace_transcripts(clip_id, items)
    replace_segments(clip_id, ["speech"], speech_segs)
    update_clip_fields(clip_id, {"transcribed_at": now_ts()})
    return {
        "clip_id": clip_id,
        "segments": len(items),
        "language": detected_lang,
        "device": _WHISPER_DEVICE_USED,
    }


def compute_auto_cut_intervals(
    clip_id: str,
    threshold_db: float = -35.0,
    min_silence_ms: int = 450,
    pad_before_ms: int = 120,
    pad_after_ms: int = 180,
    use_transcript_if_available: bool = True,
) -> Dict[str, Any]:
    """Compute speech-active keep intervals & silence cut intervals (auto-editor style).

    Returns exact keep/cut ranges plus time-saved stats, ready for Premiere Pro XML export!
    """
    clip = get_clip(clip_id)
    if not clip:
        raise ValueError(f"Clip not found: {clip_id}")
    duration = float(clip.get("duration") or 0.0)
    if duration <= 0.1:
        return {"clip_id": clip_id, "duration": 0.0, "keep": [], "cut": [], "saved_sec": 0.0}

    pad_b = pad_before_ms / 1000.0
    pad_a = pad_after_ms / 1000.0
    min_sil = min_silence_ms / 1000.0

    # Option A: If clip has Whisper transcripts, combine included speech spans cleanly
    raw_keeps: List[Tuple[float, float, str]] = []
    if use_transcript_if_available:
        trs = list_transcripts(clip_id)
        if trs:
            for t in trs:
                if t.get("included", True):
                    s = max(0.0, float(t["start_sec"]) - pad_b)
                    e = min(duration, float(t["end_sec"]) + pad_a)
                    raw_keeps.append((s, e, t["text"][:32]))

    # Option B: Direct FFmpeg audio RMS loudness envelope (works instantly without Whisper!)
    if not raw_keeps:
        sr = 8000
        cmd = [
            str(FFMPEG_EXE),
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            clip["file_path"],
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(sr),
            "-f",
            "s16le",
            "-",
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and len(proc.stdout) >= 400:
            samples = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
            win = int(sr * 0.025)  # 25ms precision
            n_win = len(samples) // win
            blocks = samples[: n_win * win].reshape(n_win, win)
            rms = np.sqrt(np.mean(blocks * blocks, axis=1) + 1e-10)
            db = 20.0 * np.log10(rms)
            active = db >= threshold_db

            s_idx: Optional[int] = None
            for i, act in enumerate(active):
                if act and s_idx is None:
                    s_idx = i
                elif not act and s_idx is not None:
                    raw_keeps.append((max(0.0, s_idx * 0.025 - pad_b), min(duration, i * 0.025 + pad_a), "有效人声"))
                    s_idx = None
            if s_idx is not None:
                raw_keeps.append((max(0.0, s_idx * 0.025 - pad_b), duration, "有效人声"))

    if not raw_keeps:
        return {
            "clip_id": clip_id,
            "duration": round(duration, 3),
            "kept_sec": round(duration, 3),
            "keep": [{"start_sec": 0.0, "end_sec": round(duration, 3), "label": "完整片段（未检测到静音停顿）"}],
            "cut": [],
            "saved_sec": 0.0,
            "saved_pct": 0.0,
        }

    # Merge intervals separated by gaps shorter than min_silence_ms
    raw_keeps.sort(key=lambda x: x[0])
    merged: List[List[Any]] = [[raw_keeps[0][0], raw_keeps[0][1], raw_keeps[0][2]]]
    for s, e, lbl in raw_keeps[1:]:
        if s - merged[-1][1] < min_sil:
            merged[-1][1] = max(merged[-1][1], e)
            if lbl and lbl not in merged[-1][2]:
                merged[-1][2] = (merged[-1][2] + " / " + lbl)[:48]
        else:
            merged.append([s, e, lbl])

    keeps = [{"start_sec": round(s, 3), "end_sec": round(e, 3), "label": lbl} for s, e, lbl in merged if e - s >= 0.15]
    cuts: List[Dict[str, Any]] = []
    cursor = 0.0
    for k in keeps:
        if k["start_sec"] - cursor >= 0.15:
            cuts.append({"start_sec": round(cursor, 3), "end_sec": k["start_sec"], "label": "气口/停顿"})
        cursor = k["end_sec"]
    if duration - cursor >= 0.15:
        cuts.append({"start_sec": round(cursor, 3), "end_sec": round(duration, 3), "label": "气口/停顿"})

    kept_total = sum(k["end_sec"] - k["start_sec"] for k in keeps)
    saved = max(0.0, duration - kept_total)
    return {
        "clip_id": clip_id,
        "duration": round(duration, 3),
        "kept_sec": round(kept_total, 3),
        "saved_sec": round(saved, 3),
        "saved_pct": round((saved / max(duration, 0.01)) * 100.0, 1),
        "keep": keeps,
        "cut": cuts,
    }
