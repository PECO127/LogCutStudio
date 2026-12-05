"""LogCut Studio FastAPI Server — Local RTX 5080 Log Footage Workbench for Premiere Pro."""
from __future__ import annotations

import logging
import mimetypes
import os
import shutil
import subprocess
import threading
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import (
    APP_ROOT,
    CACHE_DIR,
    CUSTOM_LUTS_DIR,
    EXPORTS_DIR,
    FFMPEG_EXE,
    FRONTEND_DIST_DIR,
    LOG_PROFILES,
    PREMIERE_SCRIPTS_DIR,
    PROXIES_DIR,
    configure_e_drive_env,
)
from .database import (
    add_manual_subclip,
    create_job,
    create_project,
    delete_project,
    delete_segment,
    get_clip,
    get_job,
    get_project,
    init_db,
    list_clips,
    list_jobs,
    list_project_keyframes,
    list_project_transcripts,
    list_projects,
    list_segments,
    list_transcripts,
    update_clip_fields,
    update_job,
    update_project_folders,
    update_transcript_included,
    upsert_clip,
)
from .lut_engine import (
    default_lut_for_profile,
    ensure_builtin_luts,
    get_lut_webgl_payload,
    list_available_luts,
)
from .premiere_bridge import (
    ensure_premiere_scripts,
    export_clip_srt,
    export_cmx3600_edl,
    export_director_contact_sheet,
    export_premiere_xml,
)
from .proxy_factory import batch_generate_proxies
from .qc_analyzer import analyze_single_clip, regenerate_clip_previews_for_lut
from .scanner import scan_folders_parallel

configure_e_drive_env()
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("logcut.server")

@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    created_luts = ensure_builtin_luts(force=False)
    if created_luts:
        logger.info("Generated %d built-in Log-to-Rec.709 3D LUTs.", len(created_luts))
    ensure_premiere_scripts()
    logger.info("LogCut Studio backend ready. Root=%s", APP_ROOT)
    yield


app = FastAPI(
    title="LogCut Studio API",
    version="1.0.0",
    lifespan=lifespan,
    telemetry={"tracing": False, "metrics": False, "logs": False},
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_PREVIEW_LOCKS: Dict[str, threading.Lock] = {}
_PREVIEW_LOCKS_GUARD = threading.Lock()


# --------------------------- Pydantic Schemas ---------------------------

class ProjectCreateReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    root_folders: List[str] = Field(default_factory=list)


class ProjectFoldersReq(BaseModel):
    root_folders: List[str]


class AnalyzeReq(BaseModel):
    clip_ids: Optional[List[str]] = None
    force: bool = False
    workers: int = 3


class VisionIndexReq(BaseModel):
    clip_ids: Optional[List[str]] = None
    force: bool = False


class TranscribeReq(BaseModel):
    clip_ids: Optional[List[str]] = None
    model_size: str = "small"
    language: Optional[str] = "zh"
    force: bool = False


class FullPipelineReq(BaseModel):
    run_vision: bool = True
    run_transcribe: bool = False
    whisper_model: str = "small"
    language: Optional[str] = "zh"
    qc_workers: int = 3


class ClipPatchReq(BaseModel):
    log_profile: Optional[str] = None
    assigned_lut: Optional[str] = None
    rating: Optional[int] = None
    tier: Optional[str] = None
    is_favorite: Optional[bool] = None
    is_rejected: Optional[bool] = None
    in_point: Optional[float] = None
    out_point: Optional[float] = None
    notes: Optional[str] = None


class BatchClipPatchReq(BaseModel):
    clip_ids: List[str]
    log_profile: Optional[str] = None
    assigned_lut: Optional[str] = None
    tier: Optional[str] = None
    is_favorite: Optional[bool] = None
    is_rejected: Optional[bool] = None
    refresh_previews: bool = False


class SubclipCreateReq(BaseModel):
    start_sec: float
    end_sec: float
    label: str = "精选片段"


class VisualSearchReq(BaseModel):
    query: str
    top_k: int = 30


class AutoCutPreviewReq(BaseModel):
    threshold_db: float = -35.0
    min_silence_ms: int = 450
    pad_before_ms: int = 120
    pad_after_ms: int = 180
    use_transcript_if_available: bool = True


class TranscriptPatchReq(BaseModel):
    included: bool


class ProxyBatchReq(BaseModel):
    clip_ids: Optional[List[str]] = None
    only_usable: bool = True
    output_dir: Optional[str] = None
    preset: str = "nvenc_h264_fast"
    resolution_height: int = 720
    burn_lut: bool = True
    burn_timecode: bool = False
    overwrite: bool = False


class PremiereExportReq(BaseModel):
    mode: str = "pancake_selects"  # organized_bins | clean_selects | pancake_selects | speech_rough_cut
    bin_strategy: str = "tier"  # tier | log_profile | camera | tag | take_group
    clip_ids: Optional[List[str]] = None
    sequence_name: Optional[str] = None
    target_fps: Optional[float] = None
    include_bins: bool = True
    speech_only_included: bool = True
    silence_pad_ms: int = 120


class OpenPathReq(BaseModel):
    path: str


# --------------------------- System Endpoints ---------------------------

@app.get("/api/system/info")
def api_system_info() -> Dict[str, Any]:
    import shutil as _shutil

    gpu_name = ""
    cuda_ok = False
    torch_ver = ""
    vram_total_gb = 0.0
    vram_free_gb = 0.0
    try:
        import torch

        torch_ver = torch.__version__
        cuda_ok = torch.cuda.is_available()
        if cuda_ok:
            gpu_name = torch.cuda.get_device_name(0)
            free_b, total_b = torch.cuda.mem_get_info(0)
            vram_total_gb = round(total_b / (1024**3), 1)
            vram_free_gb = round(free_b / (1024**3), 1)
    except Exception:
        pass

    disk = _shutil.disk_usage(str(APP_ROOT))
    from .ai_speech import get_whisper_status
    from .ai_vision import get_siglip_status

    return {
        "app": "LogCut Studio",
        "version": "1.1.0",
        "app_root": str(APP_ROOT),
        "ffmpeg_ready": FFMPEG_EXE.is_file(),
        "torch_version": torch_ver,
        "cuda_available": cuda_ok,
        "gpu_name": gpu_name,
        "vram_total_gb": vram_total_gb,
        "vram_free_gb": vram_free_gb,
        "low_vram_mode": bool(cuda_ok and vram_total_gb <= 9.5),
        "disk_free_gb": round(disk.free / (1024**3), 2),
        "disk_total_gb": round(disk.total / (1024**3), 2),
        "luts_count": len(list_available_luts()),
        "exports_dir": str(EXPORTS_DIR),
        "proxies_dir": str(PROXIES_DIR),
        "premiere_scripts_dir": str(PREMIERE_SCRIPTS_DIR),
        "vision": get_siglip_status(),
        "whisper": get_whisper_status(),
    }


@app.post("/api/system/free-vram")
def api_free_vram() -> Dict[str, Any]:
    """Unload cached AI models & clear CUDA cache to return full VRAM to Premiere Pro."""
    from .ai_speech import unload_whisper
    from .ai_vision import get_vram_gb, unload_siglip

    u_vis = unload_siglip()
    u_asr = unload_whisper()
    total_gb, free_gb = get_vram_gb()
    return {
        "ok": True,
        "unloaded_vision": u_vis,
        "unloaded_whisper": u_asr,
        "vram_total_gb": total_gb,
        "vram_free_gb": free_gb,
    }


@app.post("/api/system/browse-folder")
def api_browse_folder() -> Dict[str, Any]:
    """Open a native Windows folder dialog so editor can pick a camera card / drive directly."""
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$f = New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$f.Description = '选择相机素材根目录或存储卡文件夹'; "
        "$f.UseDescriptionForTitle = $true; "
        "$f.ShowNewFolderButton = $false; "
        "if ($f.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $f.SelectedPath }"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        chosen = proc.stdout.strip()
        return {"path": chosen, "cancelled": not bool(chosen)}
    except Exception as exc:
        return {"path": "", "cancelled": True, "error": str(exc)}


@app.post("/api/system/open-path")
def api_open_path(req: OpenPathReq) -> Dict[str, Any]:
    p = Path(req.path)
    if not p.exists():
        raise HTTPException(status_code=404, detail="路径不存在")
    try:
        if p.is_file():
            subprocess.Popen(["explorer", "/select,", str(p)])
        else:
            subprocess.Popen(["explorer", str(p)])
        return {"ok": True}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# --------------------------- LUT & Profile Endpoints ---------------------------

@app.get("/api/luts")
def api_list_luts() -> Dict[str, Any]:
    return {
        "luts": list_available_luts(),
        "log_profiles": [
            {"name": k, **v} for k, v in LOG_PROFILES.items()
        ],
    }


@app.get("/api/luts/{filename}/webgl")
def api_lut_webgl(filename: str) -> Dict[str, Any]:
    try:
        return get_lut_webgl_payload(filename)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"LUT 未找到: {filename}")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/luts/upload")
async def api_upload_lut(file: UploadFile = File(...)) -> Dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".cube"):
        raise HTTPException(status_code=400, detail="请上传 .cube 格式的 3D LUT 文件")
    safe_name = Path(file.filename).name
    dst = CUSTOM_LUTS_DIR / safe_name
    content = await file.read()
    dst.write_bytes(content)
    # Validate parse immediately
    from .lut_engine import parse_cube_lut

    try:
        size, _ = parse_cube_lut(dst)
    except Exception as exc:
        dst.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"无效的 .cube 文件: {exc}")
    return {"ok": True, "filename": safe_name, "size": size, "path": str(dst)}


# --------------------------- Project CRUD ---------------------------

@app.get("/api/projects")
def api_list_projects() -> List[Dict[str, Any]]:
    return list_projects()


@app.post("/api/projects")
def api_create_project(req: ProjectCreateReq) -> Dict[str, Any]:
    clean_folders = [f.strip().strip('"') for f in req.root_folders if f.strip()]
    return create_project(req.name.strip(), clean_folders)


@app.get("/api/projects/{project_id}")
def api_get_project(project_id: str) -> Dict[str, Any]:
    p = get_project(project_id)
    if not p:
        raise HTTPException(status_code=404, detail="项目不存在")
    clips = list_clips(project_id)
    p["clip_count"] = len(clips)
    p["total_size"] = sum(c.get("file_size", 0) for c in clips)
    p["total_duration"] = round(sum(c.get("duration", 0.0) for c in clips), 2)
    p["analyzed_count"] = sum(1 for c in clips if c.get("analyzed_at"))
    p["embedded_count"] = sum(1 for c in clips if c.get("embedded_at"))
    p["transcribed_count"] = sum(1 for c in clips if c.get("transcribed_at"))
    p["proxy_count"] = sum(1 for c in clips if c.get("proxy_status") == "DONE")
    return p


@app.put("/api/projects/{project_id}/folders")
def api_update_project_folders(project_id: str, req: ProjectFoldersReq) -> Dict[str, Any]:
    clean_folders = [f.strip().strip('"') for f in req.root_folders if f.strip()]
    p = update_project_folders(project_id, clean_folders)
    if not p:
        raise HTTPException(status_code=404, detail="项目不存在")
    return p


@app.delete("/api/projects/{project_id}")
def api_delete_project(project_id: str) -> Dict[str, Any]:
    ok = delete_project(project_id)
    if not ok:
        raise HTTPException(status_code=404, detail="项目不存在")
    return {"ok": True}


# --------------------------- Background Jobs & Pipelines ---------------------------

def _run_scan_job(job_id: str, project_id: str) -> Dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        update_job(job_id, status="failed", error="项目不存在")
        return {}
    folders = proj.get("root_folders") or []
    update_job(job_id, status="running", progress=5.0, message="正在扫描素材文件夹与相机元数据...")

    def on_prog(done: int, total: int, fname: str):
        pct = 5.0 + (done / max(1, total)) * 85.0
        update_job(
            job_id,
            progress=pct,
            completed_items=done,
            total_items=total,
            current_item=fname,
            message=f"解析元数据 ({done}/{total}): {fname}",
        )

    probed = scan_folders_parallel(folders, max_workers=8, on_progress=on_prog)
    inserted = 0
    for item in probed:
        upsert_clip(project_id, item)
        inserted += 1

    res = {"scanned_clips": inserted}
    update_job(
        job_id,
        status="done",
        progress=100.0,
        completed_items=inserted,
        total_items=inserted,
        message=f"扫描完成，共发现 {inserted} 条素材",
        result=res,
    )
    return res


def _run_analyze_job(job_id: str, project_id: str, clip_ids: Optional[List[str]], force: bool, workers: int) -> Dict[str, Any]:
    clips = list_clips(project_id)
    if clip_ids:
        cid_set = set(clip_ids)
        clips = [c for c in clips if c["id"] in cid_set]
    todo = [c for c in clips if force or not c.get("analyzed_at")]
    total = len(todo)
    if total == 0:
        res = {"analyzed": 0}
        update_job(job_id, status="done", progress=100.0, message="所有素材已完成灰片体检", result=res)
        return res

    update_job(job_id, status="running", progress=1.0, total_items=total, message=f"开始灰片体检与还原预览生成 ({total} 条)...")
    done = 0
    errors = 0
    max_w = max(1, min(6, workers))

    with ThreadPoolExecutor(max_workers=max_w) as pool:
        futs = {pool.submit(analyze_single_clip, c["id"]): c for c in todo}
        for fut in as_completed(futs):
            c = futs[fut]
            done += 1
            try:
                fut.result()
            except Exception as exc:
                errors += 1
                logger.exception("Analyze error on %s: %s", c["file_name"], exc)
            update_job(
                job_id,
                progress=(done / total) * 100.0,
                completed_items=done,
                total_items=total,
                current_item=c["file_name"],
                message=f"灰片体检 & 还原雪碧图 ({done}/{total}): {c['file_name']}",
            )

    res = {"analyzed": done - errors, "errors": errors}
    update_job(
        job_id,
        status="done",
        progress=100.0,
        completed_items=done,
        total_items=total,
        message=f"灰片体检完成：{done - errors} 条成功，{errors} 条异常",
        result=res,
    )
    return res


def _run_vision_job(job_id: str, project_id: str, clip_ids: Optional[List[str]], force: bool) -> Dict[str, Any]:
    from .ai_vision import index_project_keyframes

    update_job(job_id, status="running", progress=3.0, message="正在加载 SigLIP 2 中文视觉模型 (GPU)...")

    def on_prog(done: int, total: int, fname: str):
        pct = 10.0 + (done / max(1, total)) * 82.0
        update_job(
            job_id,
            progress=pct,
            completed_items=done,
            total_items=total,
            current_item=fname,
            message=f"GPU 视觉索引 ({done}/{total} 关键帧): {fname}",
        )

    res = index_project_keyframes(project_id, clip_ids=clip_ids, force_reindex=force, on_progress=on_prog)
    update_job(
        job_id,
        status="done",
        progress=100.0,
        message=f"AI 画面索引完成：索引 {res['indexed_keyframes']} 个关键帧，自动打标与多条聚类 {res['tagged_clips']} 条素材",
        result=res,
    )
    return res


def _run_transcribe_job(
    job_id: str,
    project_id: str,
    clip_ids: Optional[List[str]],
    model_size: str,
    language: Optional[str],
    force: bool,
) -> Dict[str, Any]:
    from .ai_speech import transcribe_clip

    clips = list_clips(project_id)
    if clip_ids:
        cid_set = set(clip_ids)
        clips = [c for c in clips if c["id"] in cid_set]
    todo = [c for c in clips if int(c.get("audio_channels") or 0) > 0 and (force or not c.get("transcribed_at"))]
    total = len(todo)
    if total == 0:
        res = {"transcribed": 0}
        update_job(job_id, status="done", progress=100.0, message="没有需要识别语音的素材", result=res)
        return res

    update_job(job_id, status="running", progress=2.0, total_items=total, message=f"加载 Faster-Whisper ({model_size})...")
    ok_cnt = 0
    err_cnt = 0
    for idx, c in enumerate(todo, start=1):
        update_job(
            job_id,
            progress=((idx - 1) / total) * 100.0,
            completed_items=idx - 1,
            total_items=total,
            current_item=c["file_name"],
            message=f"语音转文字 ({idx}/{total}): {c['file_name']}",
        )
        try:
            transcribe_clip(c["id"], model_size=model_size, language=language)
            ok_cnt += 1
        except Exception as exc:
            err_cnt += 1
            logger.exception("Transcribe error on %s: %s", c["file_name"], exc)

    # Release Whisper VRAM right after batch job finishes so PR has full GPU headroom
    from .ai_speech import unload_whisper

    unload_whisper()

    res = {"transcribed": ok_cnt, "errors": err_cnt}
    update_job(
        job_id,
        status="done",
        progress=100.0,
        completed_items=total,
        total_items=total,
        message=f"语音识别完成：{ok_cnt} 条成功，{err_cnt} 条失败",
        result=res,
    )
    return res


def _run_full_pipeline_job(job_id: str, project_id: str, req: FullPipelineReq) -> None:
    try:
        update_job(job_id, status="running", progress=2.0, message="[1/3] 扫描素材与相机元数据...")
        proj = get_project(project_id)
        if not proj:
            update_job(job_id, status="failed", error="项目不存在")
            return
        probed = scan_folders_parallel(
            proj.get("root_folders") or [],
            max_workers=8,
            on_progress=lambda d, t, fn: update_job(
                job_id, progress=2.0 + (d / max(1, t)) * 18.0, current_item=fn, message=f"[1/3] 扫描元数据 ({d}/{t}): {fn}"
            ),
        )
        for item in probed:
            upsert_clip(project_id, item)

        clips = list_clips(project_id)
        todo_qc = [c for c in clips if not c.get("analyzed_at")]
        if todo_qc:
            done_qc = 0
            with ThreadPoolExecutor(max_workers=max(1, min(6, req.qc_workers))) as pool:
                futs = {pool.submit(analyze_single_clip, c["id"]): c for c in todo_qc}
                for fut in as_completed(futs):
                    c = futs[fut]
                    done_qc += 1
                    try:
                        fut.result()
                    except Exception as exc:
                        logger.warning("Pipeline QC error on %s: %s", c["file_name"], exc)
                    update_job(
                        job_id,
                        progress=20.0 + (done_qc / len(todo_qc)) * 45.0,
                        current_item=c["file_name"],
                        message=f"[2/3] 灰片体检 & 还原雪碧图 ({done_qc}/{len(todo_qc)}): {c['file_name']}",
                    )

        vision_res = {}
        if req.run_vision:
            from .ai_vision import index_project_keyframes

            update_job(job_id, progress=66.0, message="[3/3] GPU SigLIP 2 视觉索引与景别打标...")
            vision_res = index_project_keyframes(
                project_id,
                on_progress=lambda d, t, fn: update_job(
                    job_id, progress=66.0 + (d / max(1, t)) * (20.0 if req.run_transcribe else 33.0), current_item=fn, message=f"[3/3] GPU 视觉索引 ({d}/{t}): {fn}"
                ),
            )

        tr_cnt = 0
        if req.run_transcribe:
            from .ai_speech import transcribe_clip

            todo_tr = [c for c in list_clips(project_id) if int(c.get("audio_channels") or 0) > 0 and not c.get("transcribed_at")]
            for idx, c in enumerate(todo_tr, start=1):
                update_job(
                    job_id,
                    progress=86.0 + ((idx - 1) / max(1, len(todo_tr))) * 13.0,
                    current_item=c["file_name"],
                    message=f"[4/4] Faster-Whisper 语音转文字 ({idx}/{len(todo_tr)}): {c['file_name']}",
                )
                try:
                    transcribe_clip(c["id"], model_size=req.whisper_model, language=req.language)
                    tr_cnt += 1
                except Exception as exc:
                    logger.warning("Pipeline ASR error on %s: %s", c["file_name"], exc)
            from .ai_speech import unload_whisper

            unload_whisper()

        update_job(
            job_id,
            status="done",
            progress=100.0,
            message=f"一键全流程完成：共 {len(probed)} 条素材已体检并建立索引",
            result={"scanned": len(probed), "vision": vision_res, "transcribed": tr_cnt},
        )
    except Exception as exc:
        logger.exception("Pipeline failed: %s", exc)
        update_job(job_id, status="failed", error=str(exc), message=f"处理失败: {exc}")


def _spawn_thread(target, *args) -> None:
    def _wrap():
        try:
            target(*args)
        except Exception as exc:
            logger.exception("Background job crashed: %s", exc)
            if args:
                update_job(args[0], status="failed", error=str(exc), message=f"任务失败: {exc}")

    t = threading.Thread(target=_wrap, daemon=True)
    t.start()


@app.post("/api/projects/{project_id}/scan")
def api_scan_project(project_id: str) -> Dict[str, Any]:
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    job = create_job(project_id, "scan", message="正在启动扫描...")
    _spawn_thread(_run_scan_job, job["id"], project_id)
    return job


@app.post("/api/projects/{project_id}/analyze")
def api_analyze_project(project_id: str, req: AnalyzeReq) -> Dict[str, Any]:
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    job = create_job(project_id, "analyze", message="正在启动灰片体检...")
    _spawn_thread(_run_analyze_job, job["id"], project_id, req.clip_ids, req.force, req.workers)
    return job


@app.post("/api/projects/{project_id}/index-vision")
def api_index_vision(project_id: str, req: VisionIndexReq) -> Dict[str, Any]:
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    job = create_job(project_id, "vision_index", message="正在启动 GPU 视觉索引...")
    _spawn_thread(_run_vision_job, job["id"], project_id, req.clip_ids, req.force)
    return job


@app.post("/api/projects/{project_id}/transcribe")
def api_transcribe_project(project_id: str, req: TranscribeReq) -> Dict[str, Any]:
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    job = create_job(project_id, "transcribe", message="正在启动语音识别...")
    _spawn_thread(_run_transcribe_job, job["id"], project_id, req.clip_ids, req.model_size, req.language, req.force)
    return job


@app.post("/api/projects/{project_id}/pipeline")
def api_full_pipeline(project_id: str, req: FullPipelineReq) -> Dict[str, Any]:
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    job = create_job(project_id, "full_pipeline", message="正在启动一键全流程处理...")
    _spawn_thread(_run_full_pipeline_job, job["id"], project_id, req)
    return job


@app.get("/api/projects/{project_id}/jobs")
def api_project_jobs(project_id: str) -> List[Dict[str, Any]]:
    return list_jobs(project_id=project_id, limit=25)


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> Dict[str, Any]:
    j = get_job(job_id)
    if not j:
        raise HTTPException(status_code=404, detail="任务不存在")
    return j


# --------------------------- Clips & Segments ---------------------------

@app.get("/api/projects/{project_id}/clips")
def api_list_clips(
    project_id: str,
    tier: Optional[str] = None,
    log_profile: Optional[str] = None,
    tag: Optional[str] = None,
    take_group: Optional[str] = None,
    favorite_only: bool = False,
    hide_rejected: bool = False,
    q: Optional[str] = None,
) -> List[Dict[str, Any]]:
    clips = list_clips(project_id)
    out = []
    q_low = (q or "").strip().lower()
    for c in clips:
        if tier and tier != "ALL":
            if tier == "REJECT":
                if not (c.get("is_rejected") or c.get("tier") == "REJECT"):
                    continue
            elif c.get("tier") != tier:
                continue
        if log_profile and log_profile != "ALL" and c.get("log_profile") != log_profile:
            continue
        if tag and tag != "ALL" and tag not in (c.get("shot_tags") or []):
            continue
        if take_group and take_group != "ALL" and c.get("take_group_id") != take_group:
            continue
        if favorite_only and not c.get("is_favorite"):
            continue
        if hide_rejected and (c.get("is_rejected") or c.get("tier") == "REJECT"):
            continue
        if q_low:
            hay = " ".join(
                [
                    c.get("file_name", ""),
                    c.get("folder_group", ""),
                    c.get("camera_model", ""),
                    c.get("log_profile", ""),
                    c.get("notes", ""),
                    " ".join(c.get("shot_tags") or []),
                    " ".join(c.get("clip_issues") or []),
                ]
            ).lower()
            if q_low not in hay:
                continue
        # Keep grid list lightweight even for 1,000+ clip shoots (full telemetry loads in clip detail)
        qc = c.get("qc_timeline") or []
        if len(qc) > 48:
            step = max(1, len(qc) // 48)
            qc = [{"status": pt.get("status", "good")} for pt in qc[::step][:48]]
        else:
            qc = [{"status": pt.get("status", "good")} for pt in qc]
        c["qc_timeline"] = qc
        c["waveform"] = []
        c.pop("qc_timeline_json", None)
        c.pop("waveform_json", None)
        c.pop("clip_issues_json", None)
        c.pop("shot_tags_json", None)
        out.append(c)
    return out


@app.get("/api/clips/{clip_id}")
def api_get_clip_detail(clip_id: str) -> Dict[str, Any]:
    c = get_clip(clip_id)
    if not c:
        raise HTTPException(status_code=404, detail="素材不存在")
    c["segments"] = list_segments(clip_id)
    c["transcripts"] = list_transcripts(clip_id)
    return c


@app.patch("/api/clips/{clip_id}")
def api_patch_clip(clip_id: str, req: ClipPatchReq) -> Dict[str, Any]:
    data = req.model_dump(exclude_none=True)
    if "log_profile" in data and "assigned_lut" not in data:
        data["assigned_lut"] = default_lut_for_profile(data["log_profile"])
    updated = update_clip_fields(clip_id, data)
    if not updated:
        raise HTTPException(status_code=404, detail="素材不存在")
    return updated


@app.post("/api/projects/{project_id}/batch-update")
def api_batch_update_clips(project_id: str, req: BatchClipPatchReq) -> Dict[str, Any]:
    payload = req.model_dump(exclude_none=True)
    clip_ids = payload.pop("clip_ids", [])
    refresh_previews = payload.pop("refresh_previews", False)
    if "log_profile" in payload and "assigned_lut" not in payload:
        payload["assigned_lut"] = default_lut_for_profile(payload["log_profile"])
    count = 0
    for cid in clip_ids:
        if update_clip_fields(cid, payload):
            count += 1
    job = None
    if refresh_previews and clip_ids:
        job = create_job(project_id, "analyze", total_items=len(clip_ids), message="按新 LUT 重新生成预览与体检...")
        _spawn_thread(_run_analyze_job, job["id"], project_id, clip_ids, True, 3)
    return {"updated": count, "job": job}


@app.post("/api/clips/{clip_id}/refresh-lut-preview")
def api_refresh_lut_preview(clip_id: str, assigned_lut: str = Query(...)) -> Dict[str, Any]:
    updated = regenerate_clip_previews_for_lut(clip_id, assigned_lut)
    if not updated:
        raise HTTPException(status_code=404, detail="素材不存在")
    return updated


@app.post("/api/clips/{clip_id}/subclips")
def api_create_subclip(clip_id: str, req: SubclipCreateReq) -> Dict[str, Any]:
    if req.end_sec <= req.start_sec:
        raise HTTPException(status_code=400, detail="出点必须大于入点")
    return add_manual_subclip(clip_id, req.start_sec, req.end_sec, req.label)


@app.delete("/api/segments/{seg_id}")
def api_delete_segment(seg_id: str) -> Dict[str, Any]:
    return {"ok": delete_segment(seg_id)}


# --------------------------- AI Search & Speech ---------------------------

@app.post("/api/projects/{project_id}/search/visual")
def api_visual_search(project_id: str, req: VisualSearchReq) -> Dict[str, Any]:
    from .ai_vision import semantic_search

    results = semantic_search(project_id, req.query, top_k=req.top_k)
    return {"query": req.query, "count": len(results), "results": results}


@app.get("/api/projects/{project_id}/clips/{clip_id}/similar")
def api_similar_clips(project_id: str, clip_id: str, top_k: int = 16) -> Dict[str, Any]:
    from .ai_vision import find_similar_clips

    results = find_similar_clips(project_id, clip_id, top_k=top_k)
    return {"clip_id": clip_id, "results": results}


@app.get("/api/projects/{project_id}/search/transcript")
def api_transcript_search(project_id: str, q: str = "") -> Dict[str, Any]:
    items = list_project_transcripts(project_id, query=q)
    return {"query": q, "count": len(items), "results": items}


@app.patch("/api/transcripts/{transcript_id}")
def api_patch_transcript(transcript_id: str, req: TranscriptPatchReq) -> Dict[str, Any]:
    ok = update_transcript_included(transcript_id, req.included)
    if not ok:
        raise HTTPException(status_code=404, detail="文稿片段不存在")
    return {"ok": True, "included": req.included}


@app.post("/api/clips/{clip_id}/auto-cut-preview")
def api_auto_cut_preview(clip_id: str, req: AutoCutPreviewReq) -> Dict[str, Any]:
    from .ai_speech import compute_auto_cut_intervals

    return compute_auto_cut_intervals(
        clip_id,
        threshold_db=req.threshold_db,
        min_silence_ms=req.min_silence_ms,
        pad_before_ms=req.pad_before_ms,
        pad_after_ms=req.pad_after_ms,
        use_transcript_if_available=req.use_transcript_if_available,
    )


# --------------------------- Proxy Factory ---------------------------

def _run_proxy_job(job_id: str, project_id: str, req: ProxyBatchReq) -> None:
    clips = list_clips(project_id)
    if req.clip_ids:
        cid_set = set(req.clip_ids)
        clips = [c for c in clips if c["id"] in cid_set]
    elif req.only_usable:
        clips = [c for c in clips if not (c.get("is_rejected") or c.get("tier") == "REJECT")]

    cids = [c["id"] for c in clips]
    if not cids:
        update_job(job_id, status="done", progress=100.0, message="没有符合条件的素材需要转代理", result={"succeeded": 0})
        return

    update_job(job_id, status="running", progress=1.0, total_items=len(cids), message=f"启动 NVENC 硬件代理工厂 ({len(cids)} 条)...")

    def on_prog(idx: int, total: int, cname: str, detail: Dict[str, Any]):
        spd = detail.get("speed_x", 0)
        msg = f"代理转码 ({idx}/{total}): {cname}" + (f" ({spd}x 实时)" if spd else "")
        update_job(
            job_id,
            progress=(idx / total) * 100.0,
            completed_items=idx,
            total_items=total,
            current_item=cname,
            message=msg,
        )

    res = batch_generate_proxies(
        cids,
        output_dir=req.output_dir or str(PROXIES_DIR / project_id),
        preset=req.preset,
        resolution_height=req.resolution_height,
        burn_lut=req.burn_lut,
        burn_timecode=req.burn_timecode,
        overwrite=req.overwrite,
        on_progress=on_prog,
    )
    update_job(
        job_id,
        status="done",
        progress=100.0,
        completed_items=len(cids),
        total_items=len(cids),
        message=f"代理生成完成：{res['succeeded']} 条成功，{res['failed']} 条失败",
        result=res,
    )


@app.post("/api/projects/{project_id}/proxies")
def api_generate_proxies(project_id: str, req: ProxyBatchReq) -> Dict[str, Any]:
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    job = create_job(project_id, "proxy_batch", message="准备生成 NVENC 硬件代理...")
    _spawn_thread(_run_proxy_job, job["id"], project_id, req)
    return job


# --------------------------- Premiere Pro Export ---------------------------

@app.post("/api/projects/{project_id}/export/premiere")
def api_export_premiere(project_id: str, req: PremiereExportReq) -> Dict[str, Any]:
    try:
        return export_premiere_xml(
            project_id,
            mode=req.mode,
            bin_strategy=req.bin_strategy,
            clip_ids=req.clip_ids,
            sequence_name=req.sequence_name,
            target_fps=req.target_fps,
            include_bins=req.include_bins,
            speech_only_included=req.speech_only_included,
            silence_pad_ms=req.silence_pad_ms,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/clips/{clip_id}/export/srt")
def api_export_clip_srt(clip_id: str) -> Dict[str, Any]:
    try:
        return export_clip_srt(clip_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/projects/{project_id}/export/contact-sheet")
def api_export_contact_sheet(project_id: str, clip_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    try:
        return export_director_contact_sheet(project_id, clip_ids=clip_ids)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/projects/{project_id}/export/edl")
def api_export_edl(project_id: str, clip_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    try:
        return export_cmx3600_edl(project_id, clip_ids=clip_ids)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/exports/{filename}")
def api_download_export(filename: str):
    p = EXPORTS_DIR / Path(filename).name
    if not p.is_file():
        raise HTTPException(status_code=404, detail="导出文件不存在")
    return FileResponse(str(p), filename=p.name)


# --------------------------- Media Streaming & Previews ---------------------------

def _ensure_browser_playable_video(clip: Dict[str, Any]) -> Path:
    """Return a browser-playable H.264 MP4 path for smooth WebGL 3D LUT scrubbing.

    - If source is already 8-bit H.264 MP4/MOV, stream source directly (zero transcode!).
    - If source is 10-bit 4:2:2 / HEVC / MXF / ProRes (browsers can't decode 10-bit 4:2:2),
      transcode a fast Clean-Log 720p H.264 preview on RTX 5080 NVENC in ~1 second so the
      browser's WebGL 3D LUT shader can preview Original Gray vs Rec.709 LUT in real time!
    """
    src = Path(clip["file_path"])
    codec = (clip.get("codec") or "").lower()
    pix = (clip.get("pix_fmt") or "").lower()
    bit_depth = int(clip.get("bit_depth") or 8)

    is_browser_native = (
        src.suffix.lower() in (".mp4", ".m4v", ".webm")
        and codec in ("h264", "avc1", "vp8", "vp9")
        and bit_depth == 8
        and ("420" in pix or pix == "")
    )
    if is_browser_native:
        return src

    preview_dir = CACHE_DIR / "tmp" / "web_previews"
    preview_dir.mkdir(parents=True, exist_ok=True)
    out = preview_dir / f"{clip['id']}_cleanlog.mp4"
    if out.is_file() and out.stat().st_size > 2048:
        return out

    with _PREVIEW_LOCKS_GUARD:
        lock = _PREVIEW_LOCKS.setdefault(clip["id"], threading.Lock())

    with lock:
        if out.is_file() and out.stat().st_size > 2048:
            return out
        # Fast RTX 5080 Clean-Log 720p H.264 preview (preserves raw Log colors for WebGL LUT!)
        for use_nv in (True, False):
            cmd = [str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error", "-y"]
            if use_nv:
                cmd += ["-hwaccel", "cuda"]
            cmd += [
                "-i",
                str(src),
                "-map",
                "0:v:0",
                "-map",
                "0:a:0?",
                "-vf",
                "scale=-2:720:flags=fast_bilinear,format=yuv420p",
            ]
            if use_nv:
                cmd += ["-c:v", "h264_nvenc", "-preset", "p2", "-cq", "24", "-g", "15", "-bf", "0"]
            else:
                cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-g", "15", "-bf", "0"]
            cmd += ["-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out)]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=180,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0 and out.is_file() and out.stat().st_size > 2048:
                return out
    return src


def _range_file_response(path: Path, request: Request):
    file_size = path.stat().st_size
    content_type = mimetypes.guess_type(str(path))[0] or "video/mp4"
    range_header = request.headers.get("range")
    if not range_header:
        return FileResponse(str(path), media_type=content_type)

    bytes_unit, _, range_spec = range_header.partition("=")
    if bytes_unit.strip().lower() != "bytes":
        return FileResponse(str(path), media_type=content_type)

    start_s, _, end_s = range_spec.split(",")[0].partition("-")
    start = int(start_s) if start_s.strip() else 0
    end = int(end_s) if end_s.strip() else min(start + 2 * 1024 * 1024 - 1, file_size - 1)
    end = min(end, file_size - 1)
    if start >= file_size or start > end:
        raise HTTPException(status_code=416, detail="Range Not Satisfiable")
    length = end - start + 1

    def iter_chunk():
        with path.open("rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(256 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    headers = {
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
    }
    return StreamingResponse(iter_chunk(), status_code=206, media_type=content_type, headers=headers)


@app.get("/api/media/video/{clip_id}")
def api_stream_video(clip_id: str, request: Request):
    clip = get_clip(clip_id)
    if not clip or not Path(clip["file_path"]).is_file():
        raise HTTPException(status_code=404, detail="视频文件不存在")
    playable = _ensure_browser_playable_video(clip)
    return _range_file_response(playable, request)


@app.get("/api/media/thumb/{clip_id}")
def api_media_thumb(clip_id: str):
    clip = get_clip(clip_id)
    if not clip or not clip.get("thumb_path") or not Path(clip["thumb_path"]).is_file():
        raise HTTPException(status_code=404, detail="缩略图尚未生成")
    return FileResponse(clip["thumb_path"], media_type="image/jpeg")


@app.get("/api/media/sprite/{clip_id}")
def api_media_sprite(clip_id: str):
    clip = get_clip(clip_id)
    if not clip or not clip.get("sprite_path") or not Path(clip["sprite_path"]).is_file():
        raise HTTPException(status_code=404, detail="雪碧图尚未生成")
    return FileResponse(clip["sprite_path"], media_type="image/jpeg")


@app.get("/api/media/file")
def api_media_local_image(path: str = Query(...)):
    """Serve generated keyframe JPEG strictly inside APP_ROOT/data."""
    p = Path(path).resolve()
    try:
        p.relative_to(APP_ROOT.resolve())
    except ValueError:
        raise HTTPException(status_code=403, detail="禁止访问工作区外文件")
    if not p.is_file():
        raise HTTPException(status_code=404, detail="图片不存在")
    return FileResponse(str(p), media_type="image/jpeg")


# --------------------------- Serve Built React Frontend ---------------------------

if FRONTEND_DIST_DIR.is_dir():
    assets_dir = FRONTEND_DIST_DIR / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        candidate = FRONTEND_DIST_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(FRONTEND_DIST_DIR / "index.html"))
