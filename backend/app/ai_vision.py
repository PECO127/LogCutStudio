"""GPU Visual Semantic Search (SigLIP 2), Auto-Tagging & Multi-Take Clustering.

Runs 100% locally using Rec.709-restored keyframes so Log footage color/lighting queries
are dramatically more accurate than raw flat Log frames. Automatically adapts batch size
and releases VRAM for 8GB GPUs (e.g. RTX 5060) running alongside Premiere Pro.
"""
from __future__ import annotations

import gc
import logging
import os
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image

from .config import SIGLIP_MODEL_ID, configure_e_drive_env
from .database import (
    list_clips,
    list_project_keyframes,
    now_ts,
    update_clip_fields,
    update_keyframe_embeddings,
)

logger = logging.getLogger(__name__)

_MODEL_LOCK = threading.Lock()
_SIGLIP_MODEL = None
_SIGLIP_PROCESSOR = None
_SIGLIP_DEVICE = "cpu"
_TAG_TEXT_EMBEDS: Optional[Tuple[List[str], np.ndarray]] = None

# Bilingual zero-shot cinematic tags tailored for film/video editors
CINEMA_TAG_PROMPTS: List[Tuple[str, str]] = [
    ("特写/近景", "a close-up cinematic shot of a face, hands, or detailed object, shallow depth of field"),
    ("中景", "a medium shot framing a person from waist up in a film scene"),
    ("全景/远景", "a wide establishing shot showing full environment, landscape, or full body"),
    ("航拍/俯拍", "an aerial drone top-down view overlooking landscape, city, or road"),
    ("人物", "a cinematic video frame featuring a person or human portrait"),
    ("空镜/自然", "scenic empty b-roll shot of nature, mountains, trees, sea, or sky without people"),
    ("城市/建筑", "urban cityscape, street, architecture, buildings, or modern interior"),
    ("夜景/暗光", "nighttime low-light cinematic scene with street lights, neon, or dark atmosphere"),
    ("室内", "indoor interior scene inside a room, studio, office, or cafe"),
    ("室外", "outdoor daylight scene under natural sunlight or open sky"),
    ("黄金时刻/暖光", "warm golden hour sunset or sunrise cinematic lighting"),
    ("车辆/交通", "cars, road traffic, driving shot, or moving vehicle"),
    ("静物/产品", "product shot, food, coffee, table setup, or still life detail"),
]


def _extract_feature_tensor(out: Any):
    """Handle both raw Tensor and BaseModelOutputWithPooling across transformers versions."""
    import torch

    if isinstance(out, torch.Tensor):
        return out
    if hasattr(out, "pooler_output") and out.pooler_output is not None:
        return out.pooler_output
    if hasattr(out, "image_embeds") and out.image_embeds is not None:
        return out.image_embeds
    if hasattr(out, "text_embeds") and out.text_embeds is not None:
        return out.text_embeds
    if hasattr(out, "last_hidden_state"):
        return out.last_hidden_state[:, 0]
    raise TypeError(f"Unsupported feature output type: {type(out)}")


def get_vram_gb() -> Tuple[float, float]:
    """Return (total_vram_gb, free_vram_gb) on CUDA device 0, or (0.0, 0.0) on CPU."""
    try:
        import torch

        if torch.cuda.is_available():
            free_b, total_b = torch.cuda.mem_get_info(0)
            return round(total_b / (1024**3), 2), round(free_b / (1024**3), 2)
    except Exception:
        pass
    return 0.0, 0.0


def recommended_vision_batch_size() -> int:
    """Keep peak VRAM safe on 8GB cards (RTX 5060) while running fast on 16GB+ cards."""
    total_gb, free_gb = get_vram_gb()
    if total_gb <= 0:
        return 8
    if total_gb <= 9.5 or free_gb < 4.5:
        return 8
    return 24


def unload_siglip() -> bool:
    """Release SigLIP 2 model weights from GPU VRAM so Premiere Pro or Whisper gets full VRAM."""
    global _SIGLIP_MODEL, _SIGLIP_PROCESSOR, _SIGLIP_DEVICE
    with _MODEL_LOCK:
        was_loaded = _SIGLIP_MODEL is not None
        _SIGLIP_MODEL = None
        _SIGLIP_PROCESSOR = None
        _SIGLIP_DEVICE = "cpu"
    if was_loaded:
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass
        logger.info("Unloaded SigLIP 2 from GPU VRAM.")
    return was_loaded


def get_siglip_status() -> Dict[str, Any]:
    import torch

    cuda_ok = torch.cuda.is_available()
    gpu_name = torch.cuda.get_device_name(0) if cuda_ok else ""
    total_gb, free_gb = get_vram_gb()
    return {
        "model_id": SIGLIP_MODEL_ID,
        "loaded": _SIGLIP_MODEL is not None,
        "device": _SIGLIP_DEVICE if _SIGLIP_MODEL is not None else ("cuda" if cuda_ok else "cpu"),
        "cuda_available": cuda_ok,
        "gpu_name": gpu_name,
        "vram_total_gb": total_gb,
        "vram_free_gb": free_gb,
    }


def _load_siglip():
    global _SIGLIP_MODEL, _SIGLIP_PROCESSOR, _SIGLIP_DEVICE
    with _MODEL_LOCK:
        if _SIGLIP_MODEL is not None and _SIGLIP_PROCESSOR is not None:
            return _SIGLIP_MODEL, _SIGLIP_PROCESSOR, _SIGLIP_DEVICE

        # Free Whisper VRAM first so 8GB GPUs (RTX 5060) never hold two heavy models simultaneously
        try:
            from .ai_speech import unload_whisper

            unload_whisper()
        except Exception:
            pass

        configure_e_drive_env()
        import torch
        from transformers import AutoModel, AutoProcessor

        device = "cuda" if torch.cuda.is_available() else "cpu"
        dtype = torch.bfloat16 if device == "cuda" else torch.float32

        logger.info("Loading SigLIP 2 model %s on %s (%s)...", SIGLIP_MODEL_ID, device, dtype)
        try:
            processor = AutoProcessor.from_pretrained(SIGLIP_MODEL_ID)
            model = AutoModel.from_pretrained(SIGLIP_MODEL_ID, dtype=dtype).to(device).eval()
        except Exception as exc:
            logger.warning("Primary HuggingFace load failed (%s), retrying via hf-mirror.com...", exc)
            os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
            processor = AutoProcessor.from_pretrained(SIGLIP_MODEL_ID)
            model = AutoModel.from_pretrained(SIGLIP_MODEL_ID, dtype=dtype).to(device).eval()

        _SIGLIP_MODEL = model
        _SIGLIP_PROCESSOR = processor
        _SIGLIP_DEVICE = device
        logger.info("SigLIP 2 loaded successfully on %s", device)
        return _SIGLIP_MODEL, _SIGLIP_PROCESSOR, _SIGLIP_DEVICE


def encode_texts(texts: List[str]) -> np.ndarray:
    """Encode multilingual Chinese/English texts into L2-normalized float32 vectors (N, D)."""
    import torch

    model, processor, device = _load_siglip()
    # SigLIP 2 expects lowercase padding="max_length", max_length=64
    clean_texts = [t.strip().lower() for t in texts]
    inputs = processor(
        text=clean_texts,
        padding="max_length",
        truncation=True,
        max_length=64,
        return_tensors="pt",
    ).to(device)

    with torch.no_grad():
        feats = _extract_feature_tensor(model.get_text_features(**inputs))
        feats = feats.float()
        feats = feats / feats.norm(dim=-1, keepdim=True).clamp(min=1e-8)
    return feats.cpu().numpy().astype(np.float32)


def encode_images(pil_images: List[Image.Image], batch_size: int = 32) -> np.ndarray:
    """Encode RGB PIL images into L2-normalized float32 vectors (N, D)."""
    import torch

    model, processor, device = _load_siglip()
    all_vecs: List[np.ndarray] = []
    for i in range(0, len(pil_images), batch_size):
        batch = pil_images[i : i + batch_size]
        inputs = processor(images=batch, return_tensors="pt").to(device)
        # Cast pixel_values to model dtype on GPU
        if device == "cuda" and "pixel_values" in inputs:
            inputs["pixel_values"] = inputs["pixel_values"].to(dtype=next(model.parameters()).dtype)
        with torch.no_grad():
            feats = _extract_feature_tensor(model.get_image_features(**inputs))
            feats = feats.float()
            feats = feats / feats.norm(dim=-1, keepdim=True).clamp(min=1e-8)
            all_vecs.append(feats.cpu().numpy().astype(np.float32))
    if not all_vecs:
        return np.zeros((0, 768), dtype=np.float32)
    return np.concatenate(all_vecs, axis=0)


def _get_tag_embeddings() -> Tuple[List[str], np.ndarray]:
    global _TAG_TEXT_EMBEDS
    if _TAG_TEXT_EMBEDS is not None:
        return _TAG_TEXT_EMBEDS
    labels = [t[0] for t in CINEMA_TAG_PROMPTS]
    prompts = [t[1] for t in CINEMA_TAG_PROMPTS]
    vecs = encode_texts(prompts)
    _TAG_TEXT_EMBEDS = (labels, vecs)
    return _TAG_TEXT_EMBEDS


def index_project_keyframes(
    project_id: str,
    clip_ids: Optional[List[str]] = None,
    force_reindex: bool = False,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> Dict[str, Any]:
    """Compute SigLIP 2 embeddings for all Rec.709 keyframes, auto-tag clips, and group multi-takes."""
    all_kfs = list_project_keyframes(project_id, with_embeddings_only=False)
    if clip_ids is not None:
        cid_set = set(clip_ids)
        all_kfs = [k for k in all_kfs if k["clip_id"] in cid_set]

    todo = [
        k
        for k in all_kfs
        if (force_reindex or k.get("embedding") is None)
        and k.get("image_path")
        and Path(k["image_path"]).is_file()
    ]
    total = len(todo)
    if total > 0:
        # Warm up model first
        _load_siglip()
        batch_size = recommended_vision_batch_size()
        updates: List[Tuple[bytes, str]] = []
        done = 0
        for i in range(0, total, batch_size):
            chunk = todo[i : i + batch_size]
            imgs: List[Image.Image] = []
            valid_chunk: List[Dict[str, Any]] = []
            for k in chunk:
                try:
                    img = Image.open(k["image_path"]).convert("RGB")
                    imgs.append(img)
                    valid_chunk.append(k)
                except Exception as exc:
                    logger.warning("Failed reading keyframe %s: %s", k["image_path"], exc)
            if imgs:
                vecs = encode_images(imgs, batch_size=batch_size)
                for k_item, vec in zip(valid_chunk, vecs):
                    updates.append((vec.astype(np.float32).tobytes(), k_item["id"]))
            done += len(chunk)
            if on_progress:
                on_progress(done, total, chunk[-1].get("file_name", ""))
        if updates:
            update_keyframe_embeddings(updates)

    # Auto-tag clips + cluster multi-takes
    tagged_count = auto_tag_and_cluster_project(project_id)

    # Trim CUDA allocator cache (and unload full model on <=8GB GPUs so PR has headroom)
    try:
        import torch

        if torch.cuda.is_available():
            total_vram, _ = get_vram_gb()
            if total_vram <= 9.5:
                unload_siglip()
            else:
                torch.cuda.empty_cache()
    except Exception:
        pass

    return {
        "indexed_keyframes": total,
        "tagged_clips": tagged_count,
    }


def auto_tag_and_cluster_project(project_id: str) -> int:
    """Assign zero-shot cinematic tags to clips and cluster visually similar multi-takes."""
    kfs = list_project_keyframes(project_id, with_embeddings_only=True)
    if not kfs:
        return 0

    clip_vecs: Dict[str, List[np.ndarray]] = {}
    for k in kfs:
        blob = k.get("embedding")
        if not blob:
            continue
        vec = np.frombuffer(blob, dtype=np.float32)
        if vec.size == 0:
            continue
        clip_vecs.setdefault(k["clip_id"], []).append(vec)

    if not clip_vecs:
        return 0

    tag_labels, tag_matrix = _get_tag_embeddings()  # (T, D)

    clip_ids = list(clip_vecs.keys())
    mean_vecs = []
    for cid in clip_ids:
        arr = np.stack(clip_vecs[cid], axis=0)
        m = arr.mean(axis=0)
        norm = float(np.linalg.norm(m))
        if norm > 1e-8:
            m = m / norm
        mean_vecs.append(m)
    clip_matrix = np.stack(mean_vecs, axis=0)  # (C, D)

    # Zero-shot tags: pick top 3 tags above adaptive margin
    sims = clip_matrix @ tag_matrix.T  # (C, T)
    ts = now_ts()
    for i, cid in enumerate(clip_ids):
        row = sims[i]
        # Relative z-score / top-k selection (SigLIP cosine similarities cluster around 0.04..0.22)
        order = np.argsort(-row)
        best_val = float(row[order[0]])
        chosen: List[str] = []
        for idx in order[:4]:
            val = float(row[idx])
            if val >= max(0.06, best_val - 0.038) and len(chosen) < 3:
                chosen.append(tag_labels[int(idx)])
        update_clip_fields(
            cid,
            {
                "shot_tags": chosen,
                "embedded_at": ts,
            },
        )

    # Multi-Take / Similar Shot Clustering (Union-Find on cosine >= 0.865)
    n = len(clip_ids)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    if n >= 2:
        sim_cc = clip_matrix @ clip_matrix.T
        for i in range(n):
            for j in range(i + 1, n):
                if float(sim_cc[i, j]) >= 0.865:
                    union(i, j)

    groups: Dict[int, List[str]] = {}
    for i, cid in enumerate(clip_ids):
        groups.setdefault(find(i), []).append(cid)

    group_num = 0
    for members in groups.values():
        if len(members) >= 2:
            group_num += 1
            gid = f"Take组-{group_num:02d}"
            for cid in members:
                update_clip_fields(cid, {"take_group_id": gid})
        else:
            update_clip_fields(members[0], {"take_group_id": ""})

    return len(clip_ids)


def semantic_search(project_id: str, query: str, top_k: int = 30) -> List[Dict[str, Any]]:
    """Search keyframes across a project using natural Chinese or English visual descriptions."""
    query = query.strip()
    if not query:
        return []
    kfs = list_project_keyframes(project_id, with_embeddings_only=True)
    if not kfs:
        return []

    q_vec = encode_texts([query])[0]  # (D,)
    mat = np.stack([np.frombuffer(k["embedding"], dtype=np.float32) for k in kfs], axis=0)
    scores = mat @ q_vec  # (N,)

    # Aggregate best matching moments per clip
    by_clip: Dict[str, Dict[str, Any]] = {}
    for idx, k in enumerate(kfs):
        sc = float(scores[idx])
        cid = k["clip_id"]
        moment = {
            "keyframe_id": k["id"],
            "timestamp_sec": k["timestamp_sec"],
            "score": round(sc, 4),
            "image_path": k["image_path"],
        }
        if cid not in by_clip:
            by_clip[cid] = {
                "clip_id": cid,
                "file_name": k["file_name"],
                "duration": k["duration"],
                "tier": k["tier"],
                "log_profile": k["log_profile"],
                "best_score": sc,
                "best_timestamp": k["timestamp_sec"],
                "moments": [moment],
            }
        else:
            by_clip[cid]["moments"].append(moment)
            if sc > by_clip[cid]["best_score"]:
                by_clip[cid]["best_score"] = sc
                by_clip[cid]["best_timestamp"] = k["timestamp_sec"]

    ranked = sorted(by_clip.values(), key=lambda x: x["best_score"], reverse=True)[:top_k]
    if not ranked:
        return []

    # Normalize scores into intuitive 0..100 match confidence for display
    top_raw = ranked[0]["best_score"]
    min_raw = min(r["best_score"] for r in ranked)
    span = max(0.04, top_raw - min_raw)
    for item in ranked:
        item["moments"].sort(key=lambda m: m["score"], reverse=True)
        item["moments"] = item["moments"][:4]
        rel = (item["best_score"] - min_raw) / span
        # Combine absolute SigLIP similarity + relative ranking into intuitive 0..99% score
        abs_pct = max(0.0, min(1.0, (item["best_score"] - 0.03) / 0.16))
        item["match_pct"] = round(min(99.0, max(15.0, (0.6 * abs_pct + 0.4 * rel) * 98.0)), 1)
        item["best_score"] = round(item["best_score"], 4)
    return ranked


def find_similar_clips(project_id: str, clip_id: str, top_k: int = 16) -> List[Dict[str, Any]]:
    """Find visually similar shots/B-roll/takes to a given reference clip."""
    kfs = list_project_keyframes(project_id, with_embeddings_only=True)
    if not kfs:
        return []

    clip_vecs: Dict[str, List[np.ndarray]] = {}
    clip_meta: Dict[str, Dict[str, Any]] = {}
    for k in kfs:
        cid = k["clip_id"]
        clip_vecs.setdefault(cid, []).append(np.frombuffer(k["embedding"], dtype=np.float32))
        clip_meta[cid] = k

    if clip_id not in clip_vecs:
        return []

    ref = np.mean(np.stack(clip_vecs[clip_id], axis=0), axis=0)
    ref = ref / max(1e-8, float(np.linalg.norm(ref)))

    results: List[Dict[str, Any]] = []
    for cid, vecs in clip_vecs.items():
        if cid == clip_id:
            continue
        m = np.mean(np.stack(vecs, axis=0), axis=0)
        m = m / max(1e-8, float(np.linalg.norm(m)))
        sim = float(np.dot(ref, m))
        meta = clip_meta[cid]
        results.append(
            {
                "clip_id": cid,
                "file_name": meta["file_name"],
                "duration": meta["duration"],
                "tier": meta["tier"],
                "log_profile": meta["log_profile"],
                "similarity": round(sim, 4),
                "match_pct": round(max(0.0, min(99.9, sim * 100.0)), 1),
            }
        )
    results.sort(key=lambda x: x["similarity"], reverse=True)
    return results[:top_k]
