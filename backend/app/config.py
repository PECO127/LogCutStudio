"""Central configuration for LogCut Studio (100% self-contained on E: drive)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, Any

# Root directory on E:\ (never touches C:\)
APP_ROOT = Path(__file__).resolve().parents[2]
BIN_DIR = APP_ROOT / "bin"
CACHE_DIR = APP_ROOT / "cache"
MODELS_DIR = APP_ROOT / "models"
LUTS_DIR = APP_ROOT / "luts"
BUILTIN_LUTS_DIR = LUTS_DIR / "builtin"
CUSTOM_LUTS_DIR = LUTS_DIR / "custom"
DATA_DIR = APP_ROOT / "data"
THUMBS_DIR = DATA_DIR / "thumbs"
SPRITES_DIR = DATA_DIR / "sprites"
EXPORTS_DIR = DATA_DIR / "exports"
PROXIES_DIR = DATA_DIR / "proxies"
PREMIERE_SCRIPTS_DIR = APP_ROOT / "premiere_scripts"
FRONTEND_DIST_DIR = APP_ROOT / "frontend" / "dist"
DB_PATH = DATA_DIR / "logcut.db"

FFMPEG_EXE = BIN_DIR / "ffmpeg.exe"
FFPROBE_EXE = BIN_DIR / "ffprobe.exe"

# Ensure every cache / model env var stays strictly inside APP_ROOT (E:\)
def configure_e_drive_env() -> None:
    env_map = {
        "HF_HOME": str(MODELS_DIR / "hf"),
        "HUGGINGFACE_HUB_CACHE": str(MODELS_DIR / "hf" / "hub"),
        "TORCH_HOME": str(MODELS_DIR / "torch"),
        "XDG_CACHE_HOME": str(CACHE_DIR / "xdg"),
        "TMP": str(CACHE_DIR / "tmp"),
        "TEMP": str(CACHE_DIR / "tmp"),
        "PIP_CACHE_DIR": str(CACHE_DIR / "pip"),
        "UV_CACHE_DIR": str(CACHE_DIR / "uv"),
        "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
        "HF_HUB_DISABLE_XET": "1",
    }
    for key, val in env_map.items():
        os.environ[key] = val
        Path(val).mkdir(parents=True, exist_ok=True)
    for d in (
        DATA_DIR,
        THUMBS_DIR,
        SPRITES_DIR,
        EXPORTS_DIR,
        PROXIES_DIR,
        BUILTIN_LUTS_DIR,
        CUSTOM_LUTS_DIR,
    ):
        d.mkdir(parents=True, exist_ok=True)


configure_e_drive_env()

VIDEO_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".mxf",
    ".mkv",
    ".avi",
    ".mts",
    ".m2ts",
    ".m4v",
    ".mpg",
    ".mpeg",
    ".ts",
    ".webm",
}

SKIP_DIR_NAMES = {
    "$recycle.bin",
    "system volume information",
    "__macosx",
    ".git",
    "adobe premiere pro auto-save",
    "adobe premiere pro video previews",
    "media cache",
    "media cache files",
    "peak files",
    "logcut_proxies",
    "proxies",
    "proxy",
    "thmbnl",
}

# Log Profile Specification Registry
# mid_gray_ire: Expected 18% middle gray code value (0..100 IRE)
# black_floor_ire: Sensor black floor (0..100 IRE)
# clip_ire: Practical highlight clipping ceiling (0..100 IRE)
LOG_PROFILES: Dict[str, Dict[str, Any]] = {
    "Sony S-Log3 / S-Gamut3.Cine": {
        "id": "slog3_cine",
        "brand": "Sony",
        "short": "S-Log3.Cine",
        "lut_file": "Sony_SLog3_SGamut3Cine_to_Rec709.cube",
        "mid_gray_ire": 41.0,
        "black_floor_ire": 9.3,
        "clip_ire": 89.5,
        "is_log": True,
    },
    "Sony S-Log3 / S-Gamut3": {
        "id": "slog3",
        "brand": "Sony",
        "short": "S-Log3",
        "lut_file": "Sony_SLog3_SGamut3_to_Rec709.cube",
        "mid_gray_ire": 41.0,
        "black_floor_ire": 9.3,
        "clip_ire": 89.5,
        "is_log": True,
    },
    "Sony S-Log2": {
        "id": "slog2",
        "brand": "Sony",
        "short": "S-Log2",
        "lut_file": "Sony_SLog2_SGamut_to_Rec709.cube",
        "mid_gray_ire": 32.0,
        "black_floor_ire": 3.5,
        "clip_ire": 95.0,
        "is_log": True,
    },
    "Canon C-Log3": {
        "id": "clog3",
        "brand": "Canon",
        "short": "C-Log3",
        "lut_file": "Canon_CLog3_CinemaGamut_to_Rec709.cube",
        "mid_gray_ire": 34.3,
        "black_floor_ire": 12.5,
        "clip_ire": 91.5,
        "is_log": True,
    },
    "Canon C-Log2": {
        "id": "clog2",
        "brand": "Canon",
        "short": "C-Log2",
        "lut_file": "Canon_CLog2_CinemaGamut_to_Rec709.cube",
        "mid_gray_ire": 39.8,
        "black_floor_ire": 9.1,
        "clip_ire": 92.5,
        "is_log": True,
    },
    "Canon C-Log": {
        "id": "clog",
        "brand": "Canon",
        "short": "C-Log",
        "lut_file": "Canon_CLog_to_Rec709.cube",
        "mid_gray_ire": 34.3,
        "black_floor_ire": 12.5,
        "clip_ire": 93.0,
        "is_log": True,
    },
    "Panasonic V-Log": {
        "id": "vlog",
        "brand": "Panasonic",
        "short": "V-Log",
        "lut_file": "Panasonic_VLog_VGamut_to_Rec709.cube",
        "mid_gray_ire": 42.3,
        "black_floor_ire": 12.5,
        "clip_ire": 79.0,
        "is_log": True,
    },
    "DJI D-Log": {
        "id": "dlog",
        "brand": "DJI",
        "short": "D-Log",
        "lut_file": "DJI_DLog_DGamut_to_Rec709.cube",
        "mid_gray_ire": 39.8,
        "black_floor_ire": 9.8,
        "clip_ire": 93.0,
        "is_log": True,
    },
    "DJI D-Log M": {
        "id": "dlog_m",
        "brand": "DJI",
        "short": "D-Log M",
        "lut_file": "DJI_DLogM_to_Rec709.cube",
        "mid_gray_ire": 42.0,
        "black_floor_ire": 7.0,
        "clip_ire": 95.0,
        "is_log": True,
    },
    "Apple Log": {
        "id": "apple_log",
        "brand": "Apple",
        "short": "Apple Log",
        "lut_file": "Apple_Log_to_Rec709.cube",
        "mid_gray_ire": 47.0,
        "black_floor_ire": 9.0,
        "clip_ire": 95.0,
        "is_log": True,
    },
    "Fujifilm F-Log2": {
        "id": "flog2",
        "brand": "Fujifilm",
        "short": "F-Log2",
        "lut_file": "Fujifilm_FLog2_FGamut_to_Rec709.cube",
        "mid_gray_ire": 39.0,
        "black_floor_ire": 9.2,
        "clip_ire": 93.0,
        "is_log": True,
    },
    "Fujifilm F-Log": {
        "id": "flog",
        "brand": "Fujifilm",
        "short": "F-Log",
        "lut_file": "Fujifilm_FLog_FGamut_to_Rec709.cube",
        "mid_gray_ire": 46.0,
        "black_floor_ire": 9.5,
        "clip_ire": 94.0,
        "is_log": True,
    },
    "ARRI LogC3": {
        "id": "logc3",
        "brand": "ARRI",
        "short": "LogC3",
        "lut_file": "ARRI_LogC3_to_Rec709.cube",
        "mid_gray_ire": 39.1,
        "black_floor_ire": 9.3,
        "clip_ire": 93.0,
        "is_log": True,
    },
    "ARRI LogC4": {
        "id": "logc4",
        "brand": "ARRI",
        "short": "LogC4",
        "lut_file": "ARRI_LogC4_to_Rec709.cube",
        "mid_gray_ire": 27.8,
        "black_floor_ire": 9.3,
        "clip_ire": 94.0,
        "is_log": True,
    },
    "RED Log3G10": {
        "id": "log3g10",
        "brand": "RED",
        "short": "Log3G10",
        "lut_file": "RED_Log3G10_RWG_to_Rec709.cube",
        "mid_gray_ire": 33.3,
        "black_floor_ire": 8.0,
        "clip_ire": 94.0,
        "is_log": True,
    },
    "Nikon N-Log": {
        "id": "nlog",
        "brand": "Nikon",
        "short": "N-Log",
        "lut_file": "Nikon_NLog_to_Rec709.cube",
        "mid_gray_ire": 36.0,
        "black_floor_ire": 10.0,
        "clip_ire": 93.0,
        "is_log": True,
    },
    "Blackmagic Film Gen5": {
        "id": "bmd_gen5",
        "brand": "Blackmagic",
        "short": "BMD Gen5",
        "lut_file": "BMD_FilmGen5_to_Rec709.cube",
        "mid_gray_ire": 38.4,
        "black_floor_ire": 8.0,
        "clip_ire": 93.0,
        "is_log": True,
    },
    "Generic Log (通用灰片)": {
        "id": "generic_log",
        "brand": "Generic",
        "short": "通用Log",
        "lut_file": "Sony_SLog3_SGamut3Cine_to_Rec709.cube",
        "mid_gray_ire": 40.0,
        "black_floor_ire": 9.0,
        "clip_ire": 93.0,
        "is_log": True,
    },
    "Rec.709 (标准色彩)": {
        "id": "rec709",
        "brand": "Standard",
        "short": "Rec.709",
        "lut_file": "",
        "mid_gray_ire": 45.0,
        "black_floor_ire": 1.0,
        "clip_ire": 98.5,
        "is_log": False,
    },
}

SIGLIP_MODEL_ID = "google/siglip2-base-patch16-256"
WHISPER_DEFAULT_MODEL = "small"  # Fast & accurate; user can switch to medium / large-v3-turbo in UI
