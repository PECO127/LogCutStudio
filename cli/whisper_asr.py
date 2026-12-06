"""PyTorch-free, PyAV-free Faster-Whisper CUDA transcription engine (8GB/16GB GPU friendly)."""
from __future__ import annotations

import gc
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from .media_probe import FFMPEG_EXE, ROOT, configure_local_env


def _register_cuda_dll_dirs() -> None:
    """Expose local CUDA 12 / cuDNN 9 DLLs to CTranslate2 without needing PyTorch installed."""
    candidates = [
        ROOT / "bin" / "cuda_cudnn",
        ROOT / "bin" / "llama",
    ]
    # Also support pip-installed nvidia-cublas-cu12 / nvidia-cudnn-cu12 on fresh GitHub installs
    try:
        import site

        for sp in site.getsitepackages():
            nv = Path(sp) / "nvidia"
            if nv.is_dir():
                for sub in ("cublas", "cudnn", "cuda_runtime"):
                    b = nv / sub / "bin"
                    if b.is_dir():
                        candidates.append(b)
    except Exception:
        pass

    for d in candidates:
        if d.is_dir():
            os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
            if hasattr(os, "add_dll_directory"):
                try:
                    os.add_dll_directory(str(d))
                except Exception:
                    pass


def _detect_vram_gb() -> float:
    """Detect GPU total VRAM via nvidia-smi without importing PyTorch."""
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            mb = float(proc.stdout.strip().splitlines()[0])
            return round(mb / 1024.0, 1)
    except Exception:
        pass
    return 0.0


def extract_pcm_16k(video_path: str) -> Optional[np.ndarray]:
    """Decode 16kHz mono float32 waveform directly from FFmpeg pipe (bypasses PyAV 19 breaks)."""
    cmd = [
        str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error",
        "-i", video_path, "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-",
    ]
    proc = subprocess.run(
        cmd, capture_output=True, timeout=180,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0 or len(proc.stdout) < 1600:
        return None
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def load_whisper_model(model_size: str = "small"):
    configure_local_env()
    _register_cuda_dll_dirs()
    import ctranslate2
    from faster_whisper import WhisperModel

    download_root = str(ROOT / "models" / "whisper")
    Path(download_root).mkdir(parents=True, exist_ok=True)

    cuda_count = 0
    try:
        cuda_count = ctranslate2.get_cuda_device_count()
    except Exception:
        cuda_count = 0

    if cuda_count > 0:
        vram_gb = _detect_vram_gb()
        if 0 < vram_gb <= 9.5 and model_size in ("medium", "large-v3-turbo", "large-v3"):
            order = ("int8_float16", "float16", "int8")
        else:
            order = ("float16", "int8_float16", "float32")
        for ct in order:
            try:
                m = WhisperModel(model_size, device="cuda", compute_type=ct, download_root=download_root)
                return m, f"cuda ({ct})"
            except Exception:
                continue

    m = WhisperModel(model_size, device="cpu", compute_type="int8", cpu_threads=8, download_root=download_root)
    return m, "cpu (int8)"


def transcribe_array(model, audio_np: np.ndarray, language: str = "zh") -> List[Dict[str, Any]]:
    kwargs: Dict[str, Any] = {
        "beam_size": 5,
        "vad_filter": True,
        "vad_parameters": {"min_silence_duration_ms": 400},
        "word_timestamps": True,
    }
    if language and language != "auto":
        kwargs["language"] = language
    segs, _info = model.transcribe(audio_np, **kwargs)
    return [
        {"start": round(float(s.start), 2), "end": round(float(s.end), 2), "text": (s.text or "").strip()}
        for s in segs
        if (s.text or "").strip()
    ]


def release_whisper(model: Any) -> None:
    del model
    gc.collect()
