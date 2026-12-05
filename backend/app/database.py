"""SQLite persistence layer (WAL mode) for LogCut Studio."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any, Dict, Iterable, List, Optional

from .config import DB_PATH

_DB_LOCK = threading.RLock()


def now_ts() -> float:
    return time.time()


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:12]
    return f"{prefix}_{raw}" if prefix else raw


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def db_session():
    with _DB_LOCK:
        conn = _get_conn()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def init_db() -> None:
    with db_session() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                root_folders TEXT NOT NULL DEFAULT '[]',
                settings_json TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS clips (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                file_path TEXT NOT NULL,
                file_name TEXT NOT NULL,
                relative_path TEXT NOT NULL DEFAULT '',
                file_size INTEGER NOT NULL DEFAULT 0,
                folder_group TEXT NOT NULL DEFAULT '',
                card_name TEXT NOT NULL DEFAULT '',
                camera_make TEXT NOT NULL DEFAULT '',
                camera_model TEXT NOT NULL DEFAULT '',
                lens_model TEXT NOT NULL DEFAULT '',
                log_profile TEXT NOT NULL DEFAULT 'Rec.709 (标准色彩)',
                log_confidence REAL NOT NULL DEFAULT 0.5,
                assigned_lut TEXT NOT NULL DEFAULT '',
                codec TEXT NOT NULL DEFAULT '',
                pix_fmt TEXT NOT NULL DEFAULT '',
                bit_depth INTEGER NOT NULL DEFAULT 8,
                width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0,
                fps_num INTEGER NOT NULL DEFAULT 25,
                fps_den INTEGER NOT NULL DEFAULT 1,
                fps_float REAL NOT NULL DEFAULT 25.0,
                duration REAL NOT NULL DEFAULT 0.0,
                total_frames INTEGER NOT NULL DEFAULT 0,
                start_tc TEXT NOT NULL DEFAULT '00:00:00:00',
                audio_channels INTEGER NOT NULL DEFAULT 0,
                audio_sample_rate INTEGER NOT NULL DEFAULT 48000,
                audio_codec TEXT NOT NULL DEFAULT '',
                creation_time TEXT NOT NULL DEFAULT '',
                camera_flag TEXT NOT NULL DEFAULT '',
                rating INTEGER NOT NULL DEFAULT 0,
                tier TEXT NOT NULL DEFAULT 'PENDING',
                is_favorite INTEGER NOT NULL DEFAULT 0,
                is_rejected INTEGER NOT NULL DEFAULT 0,
                in_point REAL,
                out_point REAL,
                notes TEXT NOT NULL DEFAULT '',
                sharpness_score REAL,
                stability_score REAL,
                exposure_score REAL,
                overall_score REAL,
                clip_issues_json TEXT NOT NULL DEFAULT '[]',
                shot_tags_json TEXT NOT NULL DEFAULT '[]',
                take_group_id TEXT NOT NULL DEFAULT '',
                proxy_path TEXT NOT NULL DEFAULT '',
                proxy_status TEXT NOT NULL DEFAULT 'NONE',
                thumb_path TEXT NOT NULL DEFAULT '',
                sprite_path TEXT NOT NULL DEFAULT '',
                sprite_cols INTEGER NOT NULL DEFAULT 5,
                sprite_rows INTEGER NOT NULL DEFAULT 4,
                waveform_json TEXT NOT NULL DEFAULT '[]',
                qc_timeline_json TEXT NOT NULL DEFAULT '[]',
                analyzed_at REAL,
                embedded_at REAL,
                transcribed_at REAL,
                created_at REAL NOT NULL,
                UNIQUE(project_id, file_path),
                FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_clips_project ON clips(project_id);
            CREATE INDEX IF NOT EXISTS idx_clips_tier ON clips(project_id, tier);
            CREATE INDEX IF NOT EXISTS idx_clips_take_group ON clips(project_id, take_group_id);

            CREATE TABLE IF NOT EXISTS segments (
                id TEXT PRIMARY KEY,
                clip_id TEXT NOT NULL,
                seg_type TEXT NOT NULL,
                start_sec REAL NOT NULL,
                end_sec REAL NOT NULL,
                label TEXT NOT NULL DEFAULT '',
                reason TEXT NOT NULL DEFAULT '',
                score REAL NOT NULL DEFAULT 0.0,
                included INTEGER NOT NULL DEFAULT 1,
                track_hint TEXT NOT NULL DEFAULT 'V1',
                metadata_json TEXT NOT NULL DEFAULT '{}',
                FOREIGN KEY(clip_id) REFERENCES clips(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_segments_clip ON segments(clip_id);

            CREATE TABLE IF NOT EXISTS keyframes (
                id TEXT PRIMARY KEY,
                clip_id TEXT NOT NULL,
                timestamp_sec REAL NOT NULL,
                image_path TEXT NOT NULL DEFAULT '',
                sharpness REAL NOT NULL DEFAULT 0.0,
                luma_mean REAL NOT NULL DEFAULT 0.0,
                highlight_clip_pct REAL NOT NULL DEFAULT 0.0,
                shadow_crush_pct REAL NOT NULL DEFAULT 0.0,
                motion_mag REAL NOT NULL DEFAULT 0.0,
                embedding BLOB,
                FOREIGN KEY(clip_id) REFERENCES clips(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_keyframes_clip ON keyframes(clip_id);

            CREATE TABLE IF NOT EXISTS transcripts (
                id TEXT PRIMARY KEY,
                clip_id TEXT NOT NULL,
                seq_index INTEGER NOT NULL DEFAULT 0,
                start_sec REAL NOT NULL,
                end_sec REAL NOT NULL,
                text TEXT NOT NULL,
                words_json TEXT NOT NULL DEFAULT '[]',
                language TEXT NOT NULL DEFAULT 'zh',
                confidence REAL NOT NULL DEFAULT 0.0,
                included INTEGER NOT NULL DEFAULT 1,
                FOREIGN KEY(clip_id) REFERENCES clips(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_transcripts_clip ON transcripts(clip_id);

            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                job_type TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                progress REAL NOT NULL DEFAULT 0.0,
                completed_items INTEGER NOT NULL DEFAULT 0,
                total_items INTEGER NOT NULL DEFAULT 0,
                current_item TEXT NOT NULL DEFAULT '',
                message TEXT NOT NULL DEFAULT '',
                result_json TEXT NOT NULL DEFAULT '{}',
                error TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_jobs_project ON jobs(project_id, created_at DESC);
            """
        )


def row_to_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    d = dict(row)
    for k in list(d.keys()):
        if k.endswith("_json") and isinstance(d[k], str):
            base = k[:-5]
            try:
                d[base] = json.loads(d[k])
            except Exception:
                d[base] = [] if d[k].startswith("[") else {}
        elif k == "root_folders" and isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k])
            except Exception:
                d[k] = []
    return d


def serialize_clip_row(row: sqlite3.Row) -> Dict[str, Any]:
    d = row_to_dict(row) or {}
    d["is_favorite"] = bool(d.get("is_favorite", 0))
    d["is_rejected"] = bool(d.get("is_rejected", 0))
    return d


def create_project(name: str, root_folders: List[str], settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    pid = new_id("prj")
    ts = now_ts()
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO projects (id, name, root_folders, settings_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (pid, name, json.dumps(root_folders, ensure_ascii=False), json.dumps(settings or {}, ensure_ascii=False), ts, ts),
        )
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
    return row_to_dict(row) or {}


def list_projects() -> List[Dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT p.*,
                   COUNT(c.id) AS clip_count,
                   COALESCE(SUM(c.file_size), 0) AS total_size,
                   COALESCE(SUM(c.duration), 0) AS total_duration,
                   SUM(CASE WHEN c.analyzed_at IS NOT NULL THEN 1 ELSE 0 END) AS analyzed_count,
                   SUM(CASE WHEN c.embedded_at IS NOT NULL THEN 1 ELSE 0 END) AS embedded_count,
                   SUM(CASE WHEN c.transcribed_at IS NOT NULL THEN 1 ELSE 0 END) AS transcribed_count,
                   SUM(CASE WHEN c.proxy_status = 'DONE' THEN 1 ELSE 0 END) AS proxy_count,
                   SUM(CASE WHEN c.tier = 'A' THEN 1 ELSE 0 END) AS tier_a_count,
                   SUM(CASE WHEN c.tier = 'REJECT' OR c.is_rejected = 1 THEN 1 ELSE 0 END) AS reject_count
            FROM projects p
            LEFT JOIN clips c ON c.project_id = p.id
            GROUP BY p.id
            ORDER BY p.updated_at DESC
            """
        ).fetchall()
    return [row_to_dict(r) for r in rows]


def get_project(project_id: str) -> Optional[Dict[str, Any]]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    return row_to_dict(row)


def delete_project(project_id: str) -> bool:
    with db_session() as conn:
        cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        return cur.rowcount > 0


def update_project_folders(project_id: str, folders: List[str]) -> Optional[Dict[str, Any]]:
    with db_session() as conn:
        conn.execute(
            "UPDATE projects SET root_folders = ?, updated_at = ? WHERE id = ?",
            (json.dumps(folders, ensure_ascii=False), now_ts(), project_id),
        )
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    return row_to_dict(row)


def upsert_clip(project_id: str, clip_data: Dict[str, Any]) -> Dict[str, Any]:
    with db_session() as conn:
        existing = conn.execute(
            "SELECT id FROM clips WHERE project_id = ? AND file_path = ?",
            (project_id, clip_data["file_path"]),
        ).fetchone()
        if existing:
            cid = existing["id"]
            # Update technical metadata without clobbering user ratings/picks
            conn.execute(
                """
                UPDATE clips SET
                    file_name=?, relative_path=?, file_size=?, folder_group=?, card_name=?,
                    camera_make=?, camera_model=?, lens_model=?,
                    codec=?, pix_fmt=?, bit_depth=?, width=?, height=?,
                    fps_num=?, fps_den=?, fps_float=?, duration=?, total_frames=?,
                    start_tc=?, audio_channels=?, audio_sample_rate=?, audio_codec=?,
                    creation_time=?, camera_flag=?
                WHERE id=?
                """,
                (
                    clip_data["file_name"],
                    clip_data.get("relative_path", ""),
                    clip_data.get("file_size", 0),
                    clip_data.get("folder_group", ""),
                    clip_data.get("card_name", ""),
                    clip_data.get("camera_make", ""),
                    clip_data.get("camera_model", ""),
                    clip_data.get("lens_model", ""),
                    clip_data.get("codec", ""),
                    clip_data.get("pix_fmt", ""),
                    clip_data.get("bit_depth", 8),
                    clip_data.get("width", 0),
                    clip_data.get("height", 0),
                    clip_data.get("fps_num", 25),
                    clip_data.get("fps_den", 1),
                    clip_data.get("fps_float", 25.0),
                    clip_data.get("duration", 0.0),
                    clip_data.get("total_frames", 0),
                    clip_data.get("start_tc", "00:00:00:00"),
                    clip_data.get("audio_channels", 0),
                    clip_data.get("audio_sample_rate", 48000),
                    clip_data.get("audio_codec", ""),
                    clip_data.get("creation_time", ""),
                    clip_data.get("camera_flag", ""),
                    cid,
                ),
            )
        else:
            cid = new_id("clp")
            conn.execute(
                """
                INSERT INTO clips (
                    id, project_id, file_path, file_name, relative_path, file_size,
                    folder_group, card_name, camera_make, camera_model, lens_model,
                    log_profile, log_confidence, assigned_lut,
                    codec, pix_fmt, bit_depth, width, height,
                    fps_num, fps_den, fps_float, duration, total_frames,
                    start_tc, audio_channels, audio_sample_rate, audio_codec,
                    creation_time, camera_flag, created_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?
                )
                """,
                (
                    cid,
                    project_id,
                    clip_data["file_path"],
                    clip_data["file_name"],
                    clip_data.get("relative_path", ""),
                    clip_data.get("file_size", 0),
                    clip_data.get("folder_group", ""),
                    clip_data.get("card_name", ""),
                    clip_data.get("camera_make", ""),
                    clip_data.get("camera_model", ""),
                    clip_data.get("lens_model", ""),
                    clip_data.get("log_profile", "Rec.709 (标准色彩)"),
                    clip_data.get("log_confidence", 0.5),
                    clip_data.get("assigned_lut", ""),
                    clip_data.get("codec", ""),
                    clip_data.get("pix_fmt", ""),
                    clip_data.get("bit_depth", 8),
                    clip_data.get("width", 0),
                    clip_data.get("height", 0),
                    clip_data.get("fps_num", 25),
                    clip_data.get("fps_den", 1),
                    clip_data.get("fps_float", 25.0),
                    clip_data.get("duration", 0.0),
                    clip_data.get("total_frames", 0),
                    clip_data.get("start_tc", "00:00:00:00"),
                    clip_data.get("audio_channels", 0),
                    clip_data.get("audio_sample_rate", 48000),
                    clip_data.get("audio_codec", ""),
                    clip_data.get("creation_time", ""),
                    clip_data.get("camera_flag", ""),
                    now_ts(),
                ),
            )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now_ts(), project_id))
        row = conn.execute("SELECT * FROM clips WHERE id = ?", (cid,)).fetchone()
    return serialize_clip_row(row)


def list_clips(project_id: str) -> List[Dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM clips WHERE project_id = ? ORDER BY creation_time ASC, file_name ASC",
            (project_id,),
        ).fetchall()
    return [serialize_clip_row(r) for r in rows]


def get_clip(clip_id: str) -> Optional[Dict[str, Any]]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone()
    return serialize_clip_row(row) if row else None


def update_clip_fields(clip_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not fields:
        return get_clip(clip_id)
    allowed = {
        "log_profile",
        "log_confidence",
        "assigned_lut",
        "rating",
        "tier",
        "is_favorite",
        "is_rejected",
        "in_point",
        "out_point",
        "notes",
        "sharpness_score",
        "stability_score",
        "exposure_score",
        "overall_score",
        "clip_issues_json",
        "shot_tags_json",
        "take_group_id",
        "proxy_path",
        "proxy_status",
        "thumb_path",
        "sprite_path",
        "sprite_cols",
        "sprite_rows",
        "waveform_json",
        "qc_timeline_json",
        "analyzed_at",
        "embedded_at",
        "transcribed_at",
    }
    clean: Dict[str, Any] = {}
    for k, v in fields.items():
        if k in ("clip_issues", "shot_tags", "waveform", "qc_timeline"):
            clean[f"{k}_json"] = json.dumps(v, ensure_ascii=False)
        elif k in allowed:
            if k in ("is_favorite", "is_rejected") and isinstance(v, bool):
                clean[k] = 1 if v else 0
            else:
                clean[k] = v
    if not clean:
        return get_clip(clip_id)
    cols = ", ".join(f"{k} = ?" for k in clean.keys())
    vals = list(clean.values()) + [clip_id]
    with db_session() as conn:
        conn.execute(f"UPDATE clips SET {cols} WHERE id = ?", vals)
        row = conn.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone()
    return serialize_clip_row(row) if row else None


def replace_segments(clip_id: str, seg_types: Iterable[str], segments: List[Dict[str, Any]]) -> None:
    types_list = list(seg_types)
    with db_session() as conn:
        if types_list:
            q = ",".join("?" for _ in types_list)
            conn.execute(f"DELETE FROM segments WHERE clip_id = ? AND seg_type IN ({q})", [clip_id] + types_list)
        for seg in segments:
            conn.execute(
                """
                INSERT INTO segments (id, clip_id, seg_type, start_sec, end_sec, label, reason, score, included, track_hint, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    seg.get("id") or new_id("seg"),
                    clip_id,
                    seg["seg_type"],
                    float(seg["start_sec"]),
                    float(seg["end_sec"]),
                    seg.get("label", ""),
                    seg.get("reason", ""),
                    float(seg.get("score", 0.0)),
                    1 if seg.get("included", True) else 0,
                    seg.get("track_hint", "V1"),
                    json.dumps(seg.get("metadata", {}), ensure_ascii=False),
                ),
            )


def list_segments(clip_id: str) -> List[Dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM segments WHERE clip_id = ? ORDER BY start_sec ASC",
            (clip_id,),
        ).fetchall()
    res = []
    for r in rows:
        d = row_to_dict(r) or {}
        d["included"] = bool(d.get("included", 1))
        res.append(d)
    return res


def add_manual_subclip(clip_id: str, start_sec: float, end_sec: float, label: str = "精选片段") -> Dict[str, Any]:
    sid = new_id("sub")
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO segments (id, clip_id, seg_type, start_sec, end_sec, label, reason, score, included, track_hint, metadata_json)
            VALUES (?, ?, 'subclip', ?, ?, ?, 'manual', 100.0, 1, 'V2', '{}')
            """,
            (sid, clip_id, float(start_sec), float(end_sec), label),
        )
        row = conn.execute("SELECT * FROM segments WHERE id = ?", (sid,)).fetchone()
    d = row_to_dict(row) or {}
    d["included"] = bool(d.get("included", 1))
    return d


def delete_segment(seg_id: str) -> bool:
    with db_session() as conn:
        cur = conn.execute("DELETE FROM segments WHERE id = ?", (seg_id,))
        return cur.rowcount > 0


def replace_keyframes(clip_id: str, keyframes: List[Dict[str, Any]]) -> None:
    with db_session() as conn:
        conn.execute("DELETE FROM keyframes WHERE clip_id = ?", (clip_id,))
        for kf in keyframes:
            conn.execute(
                """
                INSERT INTO keyframes (id, clip_id, timestamp_sec, image_path, sharpness, luma_mean, highlight_clip_pct, shadow_crush_pct, motion_mag, embedding)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    kf.get("id") or new_id("kf"),
                    clip_id,
                    float(kf["timestamp_sec"]),
                    kf.get("image_path", ""),
                    float(kf.get("sharpness", 0.0)),
                    float(kf.get("luma_mean", 0.0)),
                    float(kf.get("highlight_clip_pct", 0.0)),
                    float(kf.get("shadow_crush_pct", 0.0)),
                    float(kf.get("motion_mag", 0.0)),
                    kf.get("embedding"),
                ),
            )


def list_project_keyframes(project_id: str, with_embeddings_only: bool = True) -> List[Dict[str, Any]]:
    sql = """
        SELECT k.*, c.file_name, c.file_path, c.duration, c.tier, c.log_profile, c.assigned_lut, c.thumb_path
        FROM keyframes k
        JOIN clips c ON c.id = k.clip_id
        WHERE c.project_id = ?
    """
    if with_embeddings_only:
        sql += " AND k.embedding IS NOT NULL"
    sql += " ORDER BY k.clip_id, k.timestamp_sec ASC"
    with db_session() as conn:
        rows = conn.execute(sql, (project_id,)).fetchall()
    return [dict(r) for r in rows]


def update_keyframe_embeddings(updates: List[tuple]) -> None:
    """updates: list of (embedding_bytes, keyframe_id)."""
    with db_session() as conn:
        conn.executemany("UPDATE keyframes SET embedding = ? WHERE id = ?", updates)


def replace_transcripts(clip_id: str, items: List[Dict[str, Any]]) -> None:
    with db_session() as conn:
        conn.execute("DELETE FROM transcripts WHERE clip_id = ?", (clip_id,))
        for idx, it in enumerate(items):
            conn.execute(
                """
                INSERT INTO transcripts (id, clip_id, seq_index, start_sec, end_sec, text, words_json, language, confidence, included)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    it.get("id") or new_id("tr"),
                    clip_id,
                    idx,
                    float(it["start_sec"]),
                    float(it["end_sec"]),
                    it["text"],
                    json.dumps(it.get("words", []), ensure_ascii=False),
                    it.get("language", "zh"),
                    float(it.get("confidence", 0.0)),
                    1 if it.get("included", True) else 0,
                ),
            )


def list_transcripts(clip_id: str) -> List[Dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM transcripts WHERE clip_id = ? ORDER BY start_sec ASC",
            (clip_id,),
        ).fetchall()
    out = []
    for r in rows:
        d = row_to_dict(r) or {}
        d["included"] = bool(d.get("included", 1))
        out.append(d)
    return out


def list_project_transcripts(project_id: str, query: str = "") -> List[Dict[str, Any]]:
    sql = """
        SELECT t.*, c.file_name, c.file_path, c.tier, c.thumb_path, c.duration
        FROM transcripts t
        JOIN clips c ON c.id = t.clip_id
        WHERE c.project_id = ?
    """
    params: List[Any] = [project_id]
    if query.strip():
        sql += " AND LOWER(t.text) LIKE ?"
        params.append(f"%{query.strip().lower()}%")
    sql += " ORDER BY c.creation_time ASC, c.file_name ASC, t.start_sec ASC"
    with db_session() as conn:
        rows = conn.execute(sql, params).fetchall()
    out = []
    for r in rows:
        d = row_to_dict(r) or {}
        d["included"] = bool(d.get("included", 1))
        out.append(d)
    return out


def update_transcript_included(transcript_id: str, included: bool) -> bool:
    with db_session() as conn:
        cur = conn.execute("UPDATE transcripts SET included = ? WHERE id = ?", (1 if included else 0, transcript_id))
        return cur.rowcount > 0


def create_job(project_id: str, job_type: str, total_items: int = 0, message: str = "") -> Dict[str, Any]:
    jid = new_id("job")
    ts = now_ts()
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO jobs (id, project_id, job_type, status, progress, completed_items, total_items, current_item, message, result_json, error, created_at, updated_at)
            VALUES (?, ?, ?, 'running', 0.0, 0, ?, '', ?, '{}', '', ?, ?)
            """,
            (jid, project_id, job_type, total_items, message, ts, ts),
        )
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
    return row_to_dict(row) or {}


def update_job(
    job_id: str,
    *,
    status: Optional[str] = None,
    progress: Optional[float] = None,
    completed_items: Optional[int] = None,
    total_items: Optional[int] = None,
    current_item: Optional[str] = None,
    message: Optional[str] = None,
    result: Optional[Dict[str, Any]] = None,
    error: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    fields: Dict[str, Any] = {"updated_at": now_ts()}
    if status is not None:
        fields["status"] = status
    if progress is not None:
        fields["progress"] = max(0.0, min(100.0, float(progress)))
    if completed_items is not None:
        fields["completed_items"] = int(completed_items)
    if total_items is not None:
        fields["total_items"] = int(total_items)
    if current_item is not None:
        fields["current_item"] = current_item
    if message is not None:
        fields["message"] = message
    if result is not None:
        fields["result_json"] = json.dumps(result, ensure_ascii=False)
    if error is not None:
        fields["error"] = error
    cols = ", ".join(f"{k} = ?" for k in fields.keys())
    vals = list(fields.values()) + [job_id]
    with db_session() as conn:
        conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", vals)
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return row_to_dict(row)


def list_jobs(project_id: Optional[str] = None, limit: int = 30) -> List[Dict[str, Any]]:
    with db_session() as conn:
        if project_id:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [row_to_dict(r) for r in rows]


def get_job(job_id: str) -> Optional[Dict[str, Any]]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return row_to_dict(row)
