"""Premiere Pro 2026 FCP7 XML (XMEML v5), SRT, EDL & ExtendScript (.jsx) Bridge.

Generates spec-compliant FCP7 XMEML v5 files that import directly into Adobe Premiere Pro
on Windows with accurate frame rates, NTSC flags, timecodes, linked audio tracks, Bins,
Clip Color Labels, and Timecoded Markers.
"""
from __future__ import annotations

import datetime
import urllib.parse
import xml.dom.minidom as minidom
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import EXPORTS_DIR, PREMIERE_SCRIPTS_DIR
from .database import get_clip, get_project, list_clips, list_segments, list_transcripts


def _fps_to_xmeml_rate(fps_float: float) -> Tuple[int, bool]:
    """Return (timebase_int, is_ntsc) matching Premiere Pro FCP7 XML conventions."""
    if abs(fps_float - 23.976) < 0.08:
        return 24, True
    if abs(fps_float - 29.97) < 0.08:
        return 30, True
    if abs(fps_float - 59.94) < 0.12:
        return 60, True
    if abs(fps_float - 119.88) < 0.2:
        return 120, True
    tb = max(1, int(round(fps_float)))
    return tb, False


def _sec_to_frames(sec: float, fps_float: float) -> int:
    return max(0, int(round(sec * fps_float)))


def _tc_to_frames(tc: str, timebase: int) -> int:
    parts = (tc or "00:00:00:00").replace(";", ":").split(":")
    if len(parts) != 4:
        return 0
    try:
        hh, mm, ss, ff = [int(p) for p in parts]
        return ((hh * 3600 + mm * 60 + ss) * timebase) + ff
    except ValueError:
        return 0


def _win_path_to_pathurl(file_path: str) -> str:
    """Convert Windows path (including Chinese chars & spaces) to Premiere FCP7 XML pathurl."""
    p = str(Path(file_path).resolve()).replace("\\", "/")
    if len(p) >= 2 and p[1] == ":":
        # Premiere on Windows expects file://localhost/E%3a/...
        drive = f"{p[0]}%3a"
        rest = urllib.parse.quote(p[2:], safe="/-_.!~*'()")
        return f"file://localhost/{drive}{rest}"
    return "file://localhost/" + urllib.parse.quote(p.lstrip("/"), safe="/-_.!~*'()")


def _sub(parent: ET.Element, tag: str, text: Optional[Any] = None, attrib: Optional[Dict[str, str]] = None) -> ET.Element:
    el = ET.SubElement(parent, tag, attrib or {})
    if text is not None:
        el.text = str(text)
    return el


def _add_rate(parent: ET.Element, timebase: int, ntsc: bool) -> None:
    r = _sub(parent, "rate")
    _sub(r, "timebase", timebase)
    _sub(r, "ntsc", "TRUE" if ntsc else "FALSE")


def _tier_to_pr_label(tier: str, is_fav: bool = False, is_rej: bool = False) -> str:
    if is_rej or tier == "REJECT":
        return "Rose"
    if is_fav or tier == "A":
        return "Forest"
    if tier == "B":
        return "Cerulean"
    if tier == "C":
        return "Mango"
    return "Iris"


def _build_file_element(clip: Dict[str, Any], file_id: str, declared_files: set[str]) -> ET.Element:
    """Build full <file id=...> definition on first use, or compact <file id=.../> reference afterwards."""
    f_el = ET.Element("file", {"id": file_id})
    if file_id in declared_files:
        return f_el
    declared_files.add(file_id)

    fps = float(clip.get("fps_float") or 25.0)
    tb, ntsc = _fps_to_xmeml_rate(fps)
    dur_frames = max(1, int(clip.get("total_frames") or _sec_to_frames(float(clip.get("duration") or 1.0), fps)))
    tc = clip.get("start_tc") or "00:00:00:00"
    is_df = ";" in tc

    _sub(f_el, "name", clip["file_name"])
    _sub(f_el, "pathurl", _win_path_to_pathurl(clip["file_path"]))
    _add_rate(f_el, tb, ntsc)
    _sub(f_el, "duration", dur_frames)

    tc_el = _sub(f_el, "timecode")
    _add_rate(tc_el, tb, ntsc)
    _sub(tc_el, "string", tc)
    _sub(tc_el, "frame", _tc_to_frames(tc, tb))
    _sub(tc_el, "displayformat", "DF" if is_df else "NDF")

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


def _add_clip_markers(parent_el: ET.Element, clip: Dict[str, Any], fps: float) -> None:
    """Attach Log profile + QC issue markers directly onto a Premiere clip/clipitem."""
    segs = list_segments(clip["id"])
    # Summary marker at frame 0 with Log Profile & Quality scores
    m0 = _sub(parent_el, "marker")
    _sub(m0, "name", f"[{clip.get('tier', 'B')}] {clip.get('log_profile', '')}")
    issues = "、".join(clip.get("clip_issues") or []) or "无明显问题"
    tags = " / ".join(clip.get("shot_tags") or [])
    comment = f"清晰:{clip.get('sharpness_score') or '-'} 稳定:{clip.get('stability_score') or '-'} 曝光:{clip.get('exposure_score') or '-'} | 问题:{issues}"
    if tags:
        comment += f" | 标签:{tags}"
    if clip.get("assigned_lut"):
        comment += f" | 推荐LUT:{clip['assigned_lut']}"
    _sub(m0, "comment", comment)
    _sub(m0, "in", 0)
    _sub(m0, "out", -1)

    for seg in segs:
        if seg["seg_type"] in ("junk", "subclip", "scene"):
            m = _sub(parent_el, "marker")
            _sub(m, "name", seg.get("label") or seg["seg_type"])
            _sub(m, "comment", seg.get("reason") or "")
            _sub(m, "in", _sec_to_frames(float(seg["start_sec"]), fps))
            _sub(m, "out", _sec_to_frames(float(seg["end_sec"]), fps))


def _pretty_xml(root: ET.Element) -> str:
    raw = ET.tostring(root, encoding="utf-8")
    parsed = minidom.parseString(raw)
    pretty = parsed.toprettyxml(indent="  ", encoding="utf-8").decode("utf-8")
    # Insert standard XMEML DOCTYPE right after XML declaration
    lines = pretty.splitlines()
    if lines and lines[0].startswith("<?xml"):
        lines.insert(1, "<!DOCTYPE xmeml>")
    return "\n".join(lines) + "\n"


def _add_bin_clip(
    bin_children: ET.Element,
    clip: Dict[str, Any],
    declared_files: set[str],
    clip_counter: List[int],
) -> None:
    clip_counter[0] += 1
    cid = f"masterclip-{clip_counter[0]}"
    file_id = f"file-{clip['id']}"
    fps = float(clip.get("fps_float") or 25.0)
    tb, ntsc = _fps_to_xmeml_rate(fps)
    dur_frames = max(1, int(clip.get("total_frames") or _sec_to_frames(float(clip.get("duration") or 1.0), fps)))

    c_el = _sub(bin_children, "clip", attrib={"id": cid})
    _sub(c_el, "name", clip["file_name"])
    _sub(c_el, "duration", dur_frames)
    _add_rate(c_el, tb, ntsc)
    _sub(c_el, "in", _sec_to_frames(float(clip["in_point"]), fps) if clip.get("in_point") is not None else -1)
    _sub(c_el, "out", _sec_to_frames(float(clip["out_point"]), fps) if clip.get("out_point") is not None else -1)
    _sub(c_el, "masterclipid", cid)

    labels = _sub(c_el, "labels")
    _sub(labels, "label2", _tier_to_pr_label(clip.get("tier", ""), bool(clip.get("is_favorite")), bool(clip.get("is_rejected"))))

    media = _sub(c_el, "media")
    v = _sub(media, "video")
    vt = _sub(v, "track")
    vci = _sub(vt, "clipitem", attrib={"id": f"{cid}-v"})
    _sub(vci, "name", clip["file_name"])
    _sub(vci, "duration", dur_frames)
    _add_rate(vci, tb, ntsc)
    _sub(vci, "start", 0)
    _sub(vci, "end", dur_frames)
    _sub(vci, "in", 0)
    _sub(vci, "out", dur_frames)
    vci.append(_build_file_element(clip, file_id, declared_files))

    ch = int(clip.get("audio_channels") or 0)
    if ch > 0:
        a = _sub(media, "audio")
        for track_idx in range(1, min(ch, 4) + 1):
            at = _sub(a, "track")
            aci = _sub(at, "clipitem", attrib={"id": f"{cid}-a{track_idx}"})
            _sub(aci, "name", clip["file_name"])
            _sub(aci, "duration", dur_frames)
            _add_rate(aci, tb, ntsc)
            _sub(aci, "start", 0)
            _sub(aci, "end", dur_frames)
            _sub(aci, "in", 0)
            _sub(aci, "out", dur_frames)
            aci.append(_build_file_element(clip, file_id, declared_files))
            st = _sub(aci, "sourcetrack")
            _sub(st, "mediatype", "audio")
            _sub(st, "trackindex", track_idx)

    _add_clip_markers(c_el, clip, fps)


def export_premiere_xml(
    project_id: str,
    *,
    mode: str = "pancake_selects",
    bin_strategy: str = "tier",
    clip_ids: Optional[List[str]] = None,
    sequence_name: Optional[str] = None,
    target_fps: Optional[float] = None,
    include_bins: bool = True,
    speech_only_included: bool = True,
    silence_pad_ms: int = 120,
) -> Dict[str, Any]:
    """Export Premiere Pro 2026 FCP7 XMEML v5 project/sequence (+ optional SRT).

    Modes:
      - 'organized_bins': Pure organized Bins + Labels + Markers (no timeline clutter)
      - 'clean_selects': Clean V1+A1 timeline containing only usable/picked segments
      - 'pancake_selects': Non-destructive 3-track timeline (V2=Highlights/Subclips, V1=Usable, V3=Disabled Junk)
      - 'speech_rough_cut': Transcript / Auto-silence-removed rough cut timeline + synced .srt
    """
    project = get_project(project_id)
    if not project:
        raise ValueError(f"Project not found: {project_id}")

    clips = list_clips(project_id)
    if clip_ids:
        cid_set = set(clip_ids)
        clips = [c for c in clips if c["id"] in cid_set]
    if not clips:
        raise ValueError("没有可导出的素材片段")

    # Determine dominant sequence resolution & fps
    if target_fps and target_fps > 0:
        seq_fps = float(target_fps)
    else:
        fps_counts: Dict[float, int] = {}
        for c in clips:
            f = round(float(c.get("fps_float") or 25.0), 3)
            fps_counts[f] = fps_counts.get(f, 0) + 1
        seq_fps = max(fps_counts.items(), key=lambda kv: kv[1])[0]

    seq_tb, seq_ntsc = _fps_to_xmeml_rate(seq_fps)
    seq_w = max(int(c.get("width") or 1920) for c in clips)
    seq_h = max(int(c.get("height") or 1080) for c in clips)

    ts_tag = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_proj = "".join(ch if ch not in '<>:"/\\|?*' else "_" for ch in project["name"])
    mode_cn = {
        "organized_bins": "智能分箱整理",
        "clean_selects": "精华拉片粗剪",
        "pancake_selects": "双轨无损筛片线",
        "speech_rough_cut": "口播文稿粗剪",
    }.get(mode, mode)
    seq_title = sequence_name or f"{safe_proj}_{mode_cn}"

    root = ET.Element("xmeml", {"version": "5"})
    proj_el = _sub(root, "project")
    _sub(proj_el, "name", f"{project['name']} - LogCut Studio")
    proj_children = _sub(proj_el, "children")

    declared_files: set[str] = set()
    clip_counter = [0]

    # 1. Build Organized Bins
    if include_bins or mode == "organized_bins":
        bins_map: Dict[str, List[Dict[str, Any]]] = {}
        for c in clips:
            if bin_strategy == "log_profile":
                bname = c.get("log_profile") or "未分类色彩"
            elif bin_strategy == "camera":
                cam = f"{c.get('camera_make', '')} {c.get('camera_model', '')}".strip() or c.get("card_name") or "未识别机位"
                bname = cam
            elif bin_strategy == "tag":
                tags = c.get("shot_tags") or []
                bname = tags[0] if tags else "未打标素材"
            elif bin_strategy == "take_group":
                bname = c.get("take_group_id") or "独立镜头"
            else:
                # Default: Quality Tier Bins
                if c.get("is_rejected") or c.get("tier") == "REJECT":
                    bname = "99_废片_失焦抖动过曝"
                elif c.get("is_favorite") or c.get("tier") == "A":
                    bname = "01_A级精选"
                elif c.get("tier") == "B":
                    bname = "02_B级可用"
                elif c.get("tier") == "C":
                    bname = "03_C级待定"
                else:
                    bname = "04_未体检素材"
            bins_map.setdefault(bname, []).append(c)

        for bname in sorted(bins_map.keys()):
            bin_el = _sub(proj_children, "bin")
            _sub(bin_el, "name", bname)
            b_children = _sub(bin_el, "children")
            for c in bins_map[bname]:
                _add_bin_clip(b_children, c, declared_files, clip_counter)

    srt_entries: List[Tuple[float, float, str]] = []
    placed_segments = 0
    total_seq_frames = 0

    # 2. Build Sequence Timeline (unless pure organized_bins mode)
    if mode != "organized_bins":
        # Collect timeline items: (clip, in_sec, out_sec, track_v_idx[1|2|3], enabled, label_text)
        timeline_items: List[Tuple[Dict[str, Any], float, float, int, bool, str]] = []

        if mode == "speech_rough_cut":
            pad = silence_pad_ms / 1000.0
            for c in clips:
                dur = float(c.get("duration") or 0.0)
                if dur <= 0.1:
                    continue
                trs = list_transcripts(c["id"])
                picked = [t for t in trs if (t.get("included", True) if speech_only_included else True)]
                if picked:
                    for t in picked:
                        s = max(0.0, float(t["start_sec"]) - pad)
                        e = min(dur, float(t["end_sec"]) + pad)
                        if e - s >= 0.12:
                            timeline_items.append((c, s, e, 1, True, t["text"]))
                else:
                    # Fallback to audio silence segments if Whisper hasn't been run
                    from .ai_speech import compute_auto_cut_intervals

                    cut_res = compute_auto_cut_intervals(c["id"], use_transcript_if_available=False)
                    for k in cut_res.get("keep", []):
                        timeline_items.append((c, float(k["start_sec"]), float(k["end_sec"]), 1, True, k.get("label", "")))
        else:
            for c in clips:
                dur = float(c.get("duration") or 0.0)
                if dur <= 0.1:
                    continue
                segs = list_segments(c["id"])
                manual_subs = [s for s in segs if s["seg_type"] == "subclip"]
                usable_segs = [s for s in segs if s["seg_type"] == "usable"]
                junk_segs = [s for s in segs if s["seg_type"] == "junk"]

                if mode == "clean_selects":
                    if c.get("is_rejected"):
                        continue
                    if manual_subs:
                        for s in manual_subs:
                            timeline_items.append((c, float(s["start_sec"]), float(s["end_sec"]), 1, True, s.get("label", "精选")))
                    elif c.get("in_point") is not None or c.get("out_point") is not None:
                        s0 = float(c.get("in_point") or 0.0)
                        s1 = float(c.get("out_point") or dur)
                        if s1 - s0 >= 0.15:
                            timeline_items.append((c, s0, s1, 1, True, "入出点片段"))
                    elif usable_segs:
                        for s in usable_segs:
                            timeline_items.append((c, float(s["start_sec"]), float(s["end_sec"]), 1, True, s.get("label", "可用")))
                    elif c.get("tier") != "REJECT":
                        timeline_items.append((c, 0.0, dur, 1, True, c.get("tier", "")))
                else:
                    # Pancake Non-Destructive Multi-Track Selects Timeline!
                    # V2 = Favorites / A-tier / Manual Subclips
                    # V1 = Usable segments
                    # V3 (Disabled) = Junk (shake / blur / overexposed / rejected)
                    if manual_subs:
                        for s in manual_subs:
                            timeline_items.append((c, float(s["start_sec"]), float(s["end_sec"]), 2, True, s.get("label", "手动精选")))
                    elif usable_segs or junk_segs:
                        combined = sorted(usable_segs + junk_segs, key=lambda x: float(x["start_sec"]))
                        for s in combined:
                            if s["seg_type"] == "junk" or c.get("is_rejected"):
                                timeline_items.append((c, float(s["start_sec"]), float(s["end_sec"]), 3, False, s.get("label", "废段")))
                            else:
                                v_trk = 2 if (c.get("is_favorite") or c.get("tier") == "A" or s.get("track_hint") == "V2") else 1
                                timeline_items.append((c, float(s["start_sec"]), float(s["end_sec"]), v_trk, True, s.get("label", "可用")))
                    else:
                        if c.get("is_rejected") or c.get("tier") == "REJECT":
                            timeline_items.append((c, 0.0, dur, 3, False, "废片"))
                        elif c.get("is_favorite") or c.get("tier") == "A":
                            timeline_items.append((c, 0.0, dur, 2, True, "A级精选"))
                        else:
                            timeline_items.append((c, 0.0, dur, 1, True, "可用"))

        seq_el = _sub(proj_children, "sequence", attrib={"id": "sequence-1"})
        _sub(seq_el, "name", seq_title)
        seq_dur_el = _sub(seq_el, "duration", 0)
        _add_rate(seq_el, seq_tb, seq_ntsc)

        seq_tc = _sub(seq_el, "timecode")
        _add_rate(seq_tc, seq_tb, seq_ntsc)
        _sub(seq_tc, "string", "01:00:00:00")
        _sub(seq_tc, "frame", seq_tb * 3600)
        _sub(seq_tc, "displayformat", "NDF")

        media = _sub(seq_el, "media")
        video = _sub(media, "video")
        vfmt = _sub(video, "format")
        vsc = _sub(vfmt, "samplecharacteristics")
        _add_rate(vsc, seq_tb, seq_ntsc)
        _sub(vsc, "width", seq_w)
        _sub(vsc, "height", seq_h)
        _sub(vsc, "anamorphic", "FALSE")
        _sub(vsc, "pixelaspectratio", "square")
        _sub(vsc, "fielddominance", "none")

        n_vtracks = 3 if mode == "pancake_selects" else 1
        v_tracks = [_sub(video, "track") for _ in range(n_vtracks)]

        audio = _sub(media, "audio")
        afmt = _sub(audio, "format")
        asc = _sub(afmt, "samplecharacteristics")
        _sub(asc, "depth", 16)
        _sub(asc, "samplerate", 48000)
        max_ch = max([min(int(c.get("audio_channels") or 0), 4) for c in clips] + [2])
        a_tracks = [_sub(audio, "track") for _ in range(max_ch)]

        cursor_frames = 0
        item_idx = 0
        v_track_counts = [0] * n_vtracks
        a_track_counts = [0] * max_ch
        for c, in_s, out_s, v_trk_1based, enabled, lbl in timeline_items:
            clip_fps = float(c.get("fps_float") or seq_fps)
            c_tb, c_ntsc = _fps_to_xmeml_rate(clip_fps)
            in_f = _sec_to_frames(in_s, seq_fps)
            out_f = _sec_to_frames(out_s, seq_fps)
            seg_len = out_f - in_f
            if seg_len < 2:
                continue

            item_idx += 1
            placed_segments += 1
            start_f = cursor_frames
            end_f = cursor_frames + seg_len
            file_id = f"file-{c['id']}"

            if mode == "speech_rough_cut" and lbl:
                srt_entries.append((start_f / seq_fps, end_f / seq_fps, lbl))

            v_idx = min(v_trk_1based, n_vtracks) - 1
            v_track_counts[v_idx] += 1
            v_clip_idx = v_track_counts[v_idx]
            vci_id = f"clipitem-v-{item_idx}"
            vci = _sub(v_tracks[v_idx], "clipitem", attrib={"id": vci_id})
            _sub(vci, "name", f"{c['file_name']}" + (f" [{lbl[:16]}]" if lbl else ""))
            _sub(vci, "enabled", "TRUE" if enabled else "FALSE")
            _sub(vci, "duration", max(out_f, int(c.get("total_frames") or out_f)))
            _add_rate(vci, seq_tb, seq_ntsc)
            _sub(vci, "start", start_f)
            _sub(vci, "end", end_f)
            _sub(vci, "in", in_f)
            _sub(vci, "out", out_f)
            vci.append(_build_file_element(c, file_id, declared_files))

            labels = _sub(vci, "labels")
            _sub(labels, "label2", "Rose" if not enabled else _tier_to_pr_label(c.get("tier", ""), v_trk_1based == 2, False))

            ch = int(c.get("audio_channels") or 0)
            a_ids: List[Tuple[str, int, int]] = []
            a_els: List[ET.Element] = []
            if ch > 0:
                for a_ch in range(1, min(ch, max_ch) + 1):
                    a_track_counts[a_ch - 1] += 1
                    a_clip_idx = a_track_counts[a_ch - 1]
                    aci_id = f"clipitem-a{a_ch}-{item_idx}"
                    a_ids.append((aci_id, a_ch, a_clip_idx))
                    aci = _sub(a_tracks[a_ch - 1], "clipitem", attrib={"id": aci_id})
                    a_els.append(aci)
                    _sub(aci, "name", c["file_name"])
                    _sub(aci, "enabled", "TRUE" if enabled else "FALSE")
                    _sub(aci, "duration", max(out_f, int(c.get("total_frames") or out_f)))
                    _add_rate(aci, seq_tb, seq_ntsc)
                    _sub(aci, "start", start_f)
                    _sub(aci, "end", end_f)
                    _sub(aci, "in", in_f)
                    _sub(aci, "out", out_f)
                    aci.append(_build_file_element(c, file_id, declared_files))
                    st = _sub(aci, "sourcetrack")
                    _sub(st, "mediatype", "audio")
                    _sub(st, "trackindex", a_ch)

            # Link video and audio clipitems bidirectionally with exact per-track clipindex!
            all_links = [(vci_id, "video", v_idx + 1, v_clip_idx, 1)] + [
                (aid, "audio", ach, acidx, ach) for aid, ach, acidx in a_ids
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

            # Add sequence marker for junk/highlights
            if lbl:
                sm = _sub(seq_el, "marker")
                _sub(sm, "name", lbl[:40])
                _sub(sm, "comment", f"{c['file_name']} ({c.get('log_profile', '')})")
                _sub(sm, "in", start_f)
                _sub(sm, "out", end_f)

            cursor_frames = end_f

        total_seq_frames = cursor_frames
        seq_dur_el.text = str(total_seq_frames)

    xml_filename = f"{safe_proj}_{mode}_{ts_tag}.xml"
    xml_path = EXPORTS_DIR / xml_filename
    xml_path.write_text(_pretty_xml(root), encoding="utf-8")

    srt_path: Optional[Path] = None
    if srt_entries:
        srt_path = EXPORTS_DIR / f"{safe_proj}_{mode}_{ts_tag}.srt"
        srt_path.write_text(_format_srt(srt_entries), encoding="utf-8-sig")

    return {
        "xml_path": str(xml_path),
        "xml_filename": xml_filename,
        "srt_path": str(srt_path) if srt_path else "",
        "srt_filename": srt_path.name if srt_path else "",
        "mode": mode,
        "sequence_name": seq_title,
        "clip_count": len(clips),
        "placed_segments": placed_segments,
        "sequence_duration_sec": round(total_seq_frames / max(seq_fps, 1.0), 2),
        "sequence_fps": seq_fps,
    }


def _fmt_srt_time(sec: float) -> str:
    ms = int(round(max(0.0, sec) * 1000))
    hh = ms // 3600000
    ms %= 3600000
    mm = ms // 60000
    ms %= 60000
    ss = ms // 1000
    ms %= 1000
    return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"


def _format_srt(entries: List[Tuple[float, float, str]]) -> str:
    blocks = []
    for idx, (s, e, text) in enumerate(entries, start=1):
        blocks.append(f"{idx}\n{_fmt_srt_time(s)} --> {_fmt_srt_time(e)}\n{text.strip()}\n")
    return "\n".join(blocks)


def export_clip_srt(clip_id: str) -> Dict[str, Any]:
    clip = get_clip(clip_id)
    if not clip:
        raise ValueError("Clip not found")
    trs = list_transcripts(clip_id)
    entries = [(float(t["start_sec"]), float(t["end_sec"]), t["text"]) for t in trs if t.get("included", True)]
    out_path = EXPORTS_DIR / f"{Path(clip['file_name']).stem}.srt"
    out_path.write_text(_format_srt(entries), encoding="utf-8-sig")
    return {"srt_path": str(out_path), "srt_filename": out_path.name, "lines": len(entries)}


def export_director_contact_sheet(project_id: str, clip_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    """Export a single self-contained offline HTML Review/Contact Sheet with Rec.709 thumbnails.

    Editors can send this single HTML file to a director/client via WeChat/Feishu;
    they can browse all Log-restored clips, check the shots they want, and click
    'Copy Selected Filenames' to send back exact clip names & timecodes.
    """
    import base64
    import html as html_lib

    proj = get_project(project_id)
    if not proj:
        raise ValueError("Project not found")
    clips = list_clips(project_id)
    if clip_ids:
        cid_set = set(clip_ids)
        clips = [c for c in clips if c["id"] in cid_set]

    cards_html = []
    for c in clips:
        img_data = ""
        tp = c.get("thumb_path")
        if tp and Path(tp).is_file():
            b64 = base64.b64encode(Path(tp).read_bytes()).decode("ascii")
            img_data = f"data:image/jpeg;base64,{b64}"
        fn = html_lib.escape(c["file_name"])
        tc = html_lib.escape(c.get("start_tc") or "00:00:00:00")
        logp = html_lib.escape(c.get("log_profile") or "")
        tier = html_lib.escape(c.get("tier") or "")
        dur = f"{float(c.get('duration') or 0):.1f}s"
        tags = html_lib.escape(" / ".join(c.get("shot_tags") or []))
        issues = html_lib.escape("、".join(c.get("clip_issues") or []))
        score = f"{c.get('overall_score'):.0f}分" if c.get("overall_score") is not None else "-"
        cards_html.append(
            f"""
            <div class="card" data-name="{fn}" data-tc="{tc}" onclick="toggleCard(this)">
              <div class="thumb">
                {'<img src="' + img_data + '" alt="' + fn + '"/>' if img_data else '<div class="noimg">无预览</div>'}
                <span class="badge tier-{tier}">{tier}</span>
                <span class="dur">{dur}</span>
              </div>
              <div class="meta">
                <div class="fname">{fn}</div>
                <div class="sub">{logp} · TC {tc} · {score}</div>
                {f'<div class="tags">{tags}</div>' if tags else ''}
                {f'<div class="issues">{issues}</div>' if issues else ''}
              </div>
            </div>
            """
        )

    title = html_lib.escape(proj["name"])
    ts_tag = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_proj = "".join(ch if ch not in '<>:"/\\|?*' else "_" for ch in proj["name"])
    out_file = EXPORTS_DIR / f"{safe_proj}_导演选片表_{ts_tag}.html"

    page = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>{title} - 灰片还原选片表 (LogCut Studio)</title>
<style>
  body {{ margin:0; font-family:"Segoe UI","Microsoft YaHei",sans-serif; background:#0b0d10; color:#e4e4e7; }}
  header {{ position:sticky; top:0; z-index:10; background:#12151b; border-bottom:1px solid #27272a; padding:14px 20px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; }}
  h1 {{ margin:0; font-size:16px; }}
  .hint {{ font-size:12px; color:#a1a1aa; }}
  .btn {{ background:#f59e0b; color:#09090b; border:none; border-radius:8px; padding:8px 14px; font-weight:700; font-size:12px; cursor:pointer; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(260px,1fr)); gap:14px; padding:20px; }}
  .card {{ background:#12151b; border:2px solid #27272a; border-radius:10px; overflow:hidden; cursor:pointer; transition:all .15s; }}
  .card.picked {{ border-color:#f59e0b; box-shadow:0 0 0 2px rgba(245,158,11,.25); }}
  .thumb {{ position:relative; aspect-ratio:16/9; background:#000; }}
  .thumb img {{ width:100%; height:100%; object-fit:cover; display:block; }}
  .noimg {{ display:flex; align-items:center; justify-content:center; height:100%; color:#52525b; font-size:12px; }}
  .badge {{ position:absolute; top:8px; left:8px; padding:2px 7px; border-radius:4px; font-size:11px; font-weight:700; background:rgba(0,0,0,.75); color:#fbbf24; }}
  .badge.tier-A {{ background:#059669; color:#fff; }}
  .badge.tier-REJECT {{ background:#e11d48; color:#fff; }}
  .dur {{ position:absolute; bottom:8px; right:8px; padding:2px 6px; border-radius:4px; font-size:11px; font-family:monospace; background:rgba(0,0,0,.8); }}
  .meta {{ padding:10px; font-size:12px; }}
  .fname {{ font-weight:700; word-break:break-all; }}
  .sub {{ color:#a1a1aa; font-size:11px; font-family:monospace; margin-top:4px; }}
  .tags {{ color:#38bdf8; font-size:11px; margin-top:4px; }}
  .issues {{ color:#fb7185; font-size:11px; margin-top:4px; }}
</style>
</head>
<body>
<header>
  <div>
    <h1>{title} · Rec.709 还原选片表 ({len(clips)} 条)</h1>
    <div class="hint">点击任意镜头卡片即可勾选，选完点右侧按钮一键复制镜头清单发回给剪辑师。</div>
  </div>
  <button class="btn" onclick="copyPicked()">复制已选镜头清单 (<span id="cnt">0</span>)</button>
</header>
<div class="grid">{''.join(cards_html)}</div>
<script>
function toggleCard(el){{ el.classList.toggle('picked'); document.getElementById('cnt').textContent=document.querySelectorAll('.card.picked').length; }}
function copyPicked(){{
  const items = Array.from(document.querySelectorAll('.card.picked')).map(el => el.dataset.name + ' (TC ' + el.dataset.tc + ')');
  if(!items.length){{ alert('请先点击勾选至少一条镜头'); return; }}
  const txt = '选片清单（共' + items.length + '条）：\\n' + items.join('\\n');
  navigator.clipboard.writeText(txt).then(()=>alert('已复制 ' + items.length + ' 条镜头清单，直接粘贴发给剪辑师即可！')).catch(()=>prompt('请手动复制：', txt));
}}
</script>
</body>
</html>"""
    out_file.write_text(page, encoding="utf-8")
    return {
        "html_path": str(out_file),
        "html_filename": out_file.name,
        "clip_count": len(clips),
    }


def _frames_to_tc(frames: int, timebase: int) -> str:
    frames = max(0, int(frames))
    tb = max(1, int(timebase))
    ff = frames % tb
    total_sec = frames // tb
    ss = total_sec % 60
    mm = (total_sec // 60) % 60
    hh = total_sec // 3600
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def export_cmx3600_edl(
    project_id: str,
    *,
    clip_ids: Optional[List[str]] = None,
    sequence_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Export clean selects as a universal CMX 3600 .edl (Premiere Pro & DaVinci Resolve compatible)."""
    proj = get_project(project_id)
    if not proj:
        raise ValueError("Project not found")
    clips = list_clips(project_id)
    if clip_ids:
        cid_set = set(clip_ids)
        clips = [c for c in clips if c["id"] in cid_set]
    clips = [c for c in clips if not (c.get("is_rejected") or c.get("tier") == "REJECT")]
    if not clips:
        raise ValueError("没有可导出的可用素材")

    title = sequence_name or f"{proj['name']}_Selects"
    lines = [f"TITLE: {title}", "FCM: NON-DROP FRAME", ""]
    rec_cursor = 25 * 3600  # 01:00:00:00
    event_no = 0

    for c in clips:
        dur = float(c.get("duration") or 0.0)
        if dur <= 0.1:
            continue
        fps = float(c.get("fps_float") or 25.0)
        tb, _ = _fps_to_xmeml_rate(fps)
        base_tc_f = _tc_to_frames(c.get("start_tc") or "00:00:00:00", tb)

        segs = list_segments(c["id"])
        picks = [s for s in segs if s["seg_type"] == "subclip"]
        if not picks:
            picks = [s for s in segs if s["seg_type"] == "usable"]
        ranges = [(float(s["start_sec"]), float(s["end_sec"])) for s in picks] if picks else [(0.0, dur)]

        reel = Path(c["file_name"]).stem[:8].upper()
        for s0, s1 in ranges:
            in_f = _sec_to_frames(s0, fps)
            out_f = _sec_to_frames(s1, fps)
            length = out_f - in_f
            if length < 2:
                continue
            event_no += 1
            src_in = _frames_to_tc(base_tc_f + in_f, tb)
            src_out = _frames_to_tc(base_tc_f + out_f, tb)
            rec_in = _frames_to_tc(rec_cursor, tb)
            rec_out = _frames_to_tc(rec_cursor + length, tb)
            rec_cursor += length

            lines.append(f"{event_no:03d}  {reel:<8s} V     C        {src_in} {src_out} {rec_in} {rec_out}")
            lines.append(f"* FROM CLIP NAME: {c['file_name']}")
            lines.append(f"* COMMENT: LOG={c.get('log_profile', '')} LUT={c.get('assigned_lut', '')}")
            lines.append("")

    ts_tag = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_proj = "".join(ch if ch not in '<>:"/\\|?*' else "_" for ch in proj["name"])
    out_path = EXPORTS_DIR / f"{safe_proj}_Selects_{ts_tag}.edl"
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return {
        "edl_path": str(out_path),
        "edl_filename": out_path.name,
        "events": event_no,
    }


def ensure_premiere_scripts() -> List[str]:
    """Write ready-to-use Premiere Pro ExtendScript (.jsx) helpers strictly on E: drive."""
    PREMIERE_SCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
    scripts = {
        "01_BatchAttachProxies.jsx": r"""// LogCut Studio - Premiere Pro 批量一键挂载代理脚本
// 使用方法：在 Premiere Pro 中通过扩展脚本运行，或拖入 ExtendScript 工具执行。
// 选择 LogCut Studio 生成代理的根目录，脚本将自动递归匹配项目里所有 <文件名>_Proxy.mp4/.mov 并挂载！
(function () {
    if (!app.project) {
        alert("请先在 Premiere Pro 中打开一个项目。");
        return;
    }
    var proxyRoot = Folder.selectDialog("选择 LogCut Studio 生成的代理文件夹 (proxies)");
    if (!proxyRoot) return;

    var proxyMap = {};
    function indexFolder(folder) {
        var files = folder.getFiles();
        for (var i = 0; i < files.length; i++) {
            var f = files[i];
            if (f instanceof Folder) {
                indexFolder(f);
            } else if (f instanceof File) {
                var n = decodeURI(f.name);
                var m = n.match(/^(.*)_Proxy\.(mp4|mov)$/i);
                if (m) {
                    proxyMap[m[1].toLowerCase()] = f.fsName;
                }
            }
        }
    }
    indexFolder(proxyRoot);

    var attached = 0;
    var skipped = 0;
    function walkBin(binItem) {
        for (var i = 0; i < binItem.children.numItems; i++) {
            var item = binItem.children[i];
            if (item.type === ProjectItemType.BIN) {
                walkBin(item);
            } else if (item.type === ProjectItemType.CLIP) {
                if (item.hasProxy && item.hasProxy()) {
                    skipped++;
                    continue;
                }
                var stem = item.name.replace(/\.[^\.]+$/, "").toLowerCase();
                if (proxyMap[stem] && item.canProxy && item.canProxy()) {
                    if (item.attachProxy(proxyMap[stem], 0)) {
                        attached++;
                    }
                }
            }
        }
    }
    walkBin(app.project.rootItem);
    alert("LogCut Studio 代理挂载完成！\n成功挂载: " + attached + " 条\n已有代理跳过: " + skipped + " 条");
})();
""",
        "02_CreateLogBinsTemplate.jsx": r"""// LogCut Studio - Premiere Pro 灰片剪辑标准分箱一键创建
(function () {
    if (!app.project) {
        alert("请先打开 Premiere Pro 项目。");
        return;
    }
    var root = app.project.rootItem;
    var bins = [
        "00_时间线_Sequences",
        "01_A级精选_Selects",
        "02_B级可用_Usable",
        "03_空镜_BRoll",
        "04_音频_音乐音效",
        "05_字幕与包装",
        "99_废片_Rejects"
    ];
    var created = 0;
    for (var i = 0; i < bins.length; i++) {
        var exists = false;
        for (var j = 0; j < root.children.numItems; j++) {
            if (root.children[j].name === bins[i]) { exists = true; break; }
        }
        if (!exists) {
            root.createBin(bins[i]);
            created++;
        }
    }
    alert("标准剪辑分箱创建完成，新建 " + created + " 个分箱。");
})();
""",
        "03_ToggleAllProxyMode.jsx": r"""// LogCut Studio - 一键切换 Premiere Pro 全局代理开关提示 & 检查未挂代理素材
(function () {
    if (!app.project) {
        alert("请先打开 Premiere Pro 项目。");
        return;
    }
    var withProxy = 0;
    var withoutProxy = 0;
    function walk(bin) {
        for (var i = 0; i < bin.children.numItems; i++) {
            var it = bin.children[i];
            if (it.type === ProjectItemType.BIN) walk(it);
            else if (it.type === ProjectItemType.CLIP) {
                if (it.hasProxy && it.hasProxy()) withProxy++;
                else withoutProxy++;
            }
        }
    }
    walk(app.project.rootItem);
    alert("当前工程代理统计：\n已挂载代理: " + withProxy + " 条\n未挂载代理: " + withoutProxy + " 条\n\n提示：在 PR 节目监视器下方点击“切换代理”按钮即可在流畅代理与原片10-bit灰片之间瞬间切换。");
})();
""",
    }
    written = []
    for fname, content in scripts.items():
        p = PREMIERE_SCRIPTS_DIR / fname
        p.write_text(content, encoding="utf-8")
        written.append(str(p))
    return written
