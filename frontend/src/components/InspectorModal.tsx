import React, { useEffect, useRef, useState } from 'react'
import {
  ChevronLeft,
  ChevronRight,
  Columns2,
  Eye,
  FolderOpen,
  Pause,
  Play,
  Plus,
  Scissors,
  Sparkles,
  Star,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import type { ClipItem, LogProfileInfo, LutInfo } from '../types'
import { api, formatBytes, formatDuration, formatTimecode } from '../api'
import { WebGLLutPlayer } from './WebGLLutPlayer'

interface InspectorModalProps {
  clipId: string
  initialSeek?: number
  luts: LutInfo[]
  logProfiles: LogProfileInfo[]
  onClose: () => void
  onPrev: () => void
  onNext: () => void
  onClipUpdated: (clip: ClipItem) => void
  onLutsReload: () => void
  onFindSimilar: (clipId: string) => void
}

export const InspectorModal: React.FC<InspectorModalProps> = ({
  clipId,
  initialSeek,
  luts,
  logProfiles,
  onClose,
  onPrev,
  onNext,
  onClipUpdated,
  onLutsReload,
  onFindSimilar,
}) => {
  const [clip, setClip] = useState<ClipItem | null>(null)
  const [loading, setLoading] = useState(true)
  const [playing, setPlaying] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState(0)
  const [lutEnabled, setLutEnabled] = useState(true)
  const [lutIntensity, setLutIntensity] = useState(1.0)
  const [splitWipe, setSplitWipe] = useState(false)
  const [falseColor, setFalseColor] = useState(false)
  const [inPt, setInPt] = useState<number | null>(null)
  const [outPt, setOutPt] = useState<number | null>(null)
  const [notes, setNotes] = useState('')
  const [subLabel, setSubLabel] = useState('精选片段')
  const [statusMsg, setStatusMsg] = useState('')

  const videoRef = useRef<HTMLVideoElement | null>(null)
  const lutUploadRef = useRef<HTMLInputElement | null>(null)

  const loadClip = async () => {
    setLoading(true)
    try {
      const detail = await api.getClip(clipId)
      setClip(detail)
      setInPt(detail.in_point)
      setOutPt(detail.out_point)
      setNotes(detail.notes || '')
      setDuration(detail.duration || 0)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    loadClip()
  }, [clipId])

  useEffect(() => {
    if (initialSeek !== undefined && videoRef.current && duration > 0) {
      videoRef.current.currentTime = Math.min(duration, Math.max(0, initialSeek))
    }
  }, [initialSeek, duration, clipId])

  const seekTo = (t: number) => {
    const v = videoRef.current
    if (!v) return
    const clamped = Math.max(0, Math.min(duration || clip?.duration || 0, t))
    v.currentTime = clamped
    setCurrentTime(clamped)
  }

  const patch = async (fields: Record<string, any>) => {
    if (!clip) return
    const updated = await api.patchClip(clip.id, fields)
    const merged = { ...clip, ...updated }
    setClip(merged)
    onClipUpdated(merged)
  }

  const saveSubclip = async () => {
    if (!clip) return
    const s = inPt ?? 0
    const e = outPt ?? (duration || clip.duration)
    if (e - s < 0.15) {
      setStatusMsg('入点与出点间隔过短')
      return
    }
    await api.createSubclip(clip.id, s, e, subLabel || '精选片段')
    await loadClip()
    setStatusMsg(`已保存精选片段 ${formatDuration(s)} - ${formatDuration(e)}`)
  }

  // NLE Muscle-Memory Keyboard Shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
      const v = videoRef.current

      if (e.key === 'Escape') {
        onClose()
      } else if (e.key === ' ') {
        e.preventDefault()
        if (v) v.paused ? v.play().catch(() => {}) : v.pause()
      } else if (e.key.toLowerCase() === 'k') {
        if (v) {
          v.playbackRate = 1
          v.pause()
        }
      } else if (e.key.toLowerCase() === 'l') {
        if (v) {
          v.playbackRate = v.paused ? 1 : Math.min(4, v.playbackRate + 0.5)
          v.play().catch(() => {})
        }
      } else if (e.key.toLowerCase() === 'j') {
        if (v) {
          v.pause()
          seekTo(v.currentTime - 1.5)
        }
      } else if (e.key === 'ArrowRight') {
        e.preventDefault()
        seekTo(currentTime + (e.shiftKey ? 0.1 : 1.0))
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault()
        seekTo(currentTime - (e.shiftKey ? 0.1 : 1.0))
      } else if (e.key.toLowerCase() === 'i') {
        setInPt(currentTime)
        patch({ in_point: currentTime })
      } else if (e.key.toLowerCase() === 'o') {
        setOutPt(currentTime)
        patch({ out_point: currentTime })
      } else if (e.key === 'Enter' && inPt !== null && outPt !== null) {
        saveSubclip()
      } else if (e.key.toLowerCase() === 'f') {
        if (clip) patch({ is_favorite: !clip.is_favorite, ...(clip.is_favorite ? {} : { is_rejected: false }) })
      } else if (e.key.toLowerCase() === 'x') {
        if (clip) patch({ is_rejected: !clip.is_rejected, tier: !clip.is_rejected ? 'REJECT' : 'B' })
      } else if (e.key === '1') {
        patch({ tier: 'A', is_rejected: false })
      } else if (e.key === '2') {
        patch({ tier: 'B', is_rejected: false })
      } else if (e.key === '3') {
        patch({ tier: 'C', is_rejected: false })
      } else if (e.key.toLowerCase() === 'w') {
        setSplitWipe((w) => !w)
      } else if (e.key.toLowerCase() === 'c') {
        setFalseColor((fc) => !fc)
      } else if (e.key === '[') {
        onPrev()
      } else if (e.key === ']') {
        onNext()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  if (loading || !clip) {
    return (
      <div className="fixed inset-0 z-50 bg-black/85 backdrop-blur-sm flex items-center justify-center">
        <div className="text-zinc-300 text-sm">正在载入灰片监视器...</div>
      </div>
    )
  }

  const totalDur = duration || clip.duration || 1
  const manualSubclips = (clip.segments || []).filter((s) => s.seg_type === 'subclip')
  const junkSegs = (clip.segments || []).filter((s) => s.seg_type === 'junk')

  return (
    <div className="fixed inset-0 z-50 bg-black/90 backdrop-blur-sm flex flex-col">
      {/* Top Bar */}
      <div className="h-12 px-4 border-b border-zinc-800 bg-[#0e1116] flex items-center justify-between gap-3 shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <button
            onClick={onPrev}
            className="p-1.5 rounded bg-zinc-800 hover:bg-zinc-700 text-zinc-200"
            title="上一条素材 ([)"
          >
            <ChevronLeft className="w-4 h-4" />
          </button>
          <button
            onClick={onNext}
            className="p-1.5 rounded bg-zinc-800 hover:bg-zinc-700 text-zinc-200"
            title="下一条素材 (])"
          >
            <ChevronRight className="w-4 h-4" />
          </button>
          <span className="font-mono text-sm font-semibold text-zinc-100 truncate">{clip.file_name}</span>
          <span className="px-2 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30 text-xs font-mono">
            {clip.log_profile}
          </span>
          <span className="text-xs font-mono text-zinc-400 hidden md:inline">
            {clip.width}×{clip.height} · {clip.fps_float}fps · {clip.bit_depth}-bit · TC {clip.start_tc}
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={() => api.openPath(clip.file_path)}
            className="px-2.5 py-1 rounded bg-zinc-800 hover:bg-zinc-700 text-xs text-zinc-300 flex items-center gap-1"
            title="在文件夹中定位原片"
          >
            <FolderOpen className="w-3.5 h-3.5" />
            定位原片
          </button>
          <button
            onClick={onClose}
            className="p-1.5 rounded bg-zinc-800 hover:bg-rose-600 text-zinc-200 transition-colors"
            title="关闭 (Esc)"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* Main Split Area */}
      <div className="flex-1 flex flex-col lg:flex-row overflow-hidden">
        {/* Left: WebGL 3D LUT Monitor + QC Timeline */}
        <div className="flex-1 p-4 flex flex-col gap-3 overflow-y-auto">
          <WebGLLutPlayer
            videoUrl={`/api/media/video/${clip.id}`}
            lutFilename={clip.assigned_lut}
            lutEnabled={lutEnabled}
            lutIntensity={lutIntensity}
            splitWipe={splitWipe}
            falseColor={falseColor}
            videoRef={videoRef}
            onTimeUpdate={setCurrentTime}
            onLoadedMetadata={(d) => setDuration(d || clip.duration)}
            onPlayStateChange={setPlaying}
          />

          {/* Player Control Bar & LUT Tools */}
          <div className="flex flex-wrap items-center gap-2 bg-[#12151b] p-2.5 rounded-lg border border-zinc-800">
            <button
              onClick={() => {
                const v = videoRef.current
                if (v) v.paused ? v.play().catch(() => {}) : v.pause()
              }}
              className="px-3 py-1.5 rounded bg-amber-500 hover:bg-amber-400 text-zinc-950 font-semibold text-xs flex items-center gap-1"
            >
              {playing ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
              {playing ? '暂停' : '播放'}
            </button>

            <span className="font-mono text-xs tabular-nums text-zinc-200 px-2">
              {formatTimecode(currentTime, clip.fps_float)} / {formatTimecode(totalDur, clip.fps_float)}
            </span>

            {/* In / Out controls */}
            <div className="flex items-center gap-1 border-l border-zinc-800 pl-2">
              <button
                onClick={() => {
                  setInPt(currentTime)
                  patch({ in_point: currentTime })
                }}
                className="px-2 py-1 rounded bg-zinc-800 hover:bg-zinc-700 text-xs font-mono text-sky-300"
                title="设入点 (I)"
              >
                入点 I {inPt !== null ? formatDuration(inPt) : '--'}
              </button>
              <button
                onClick={() => {
                  setOutPt(currentTime)
                  patch({ out_point: currentTime })
                }}
                className="px-2 py-1 rounded bg-zinc-800 hover:bg-zinc-700 text-xs font-mono text-sky-300"
                title="设出点 (O)"
              >
                出点 O {outPt !== null ? formatDuration(outPt) : '--'}
              </button>
              <button
                onClick={saveSubclip}
                className="px-2 py-1 rounded bg-sky-600/25 hover:bg-sky-600/40 border border-sky-500/40 text-xs text-sky-200 flex items-center gap-1"
                title="将当前入出点保存为子片段 (Enter)"
              >
                <Plus className="w-3.5 h-3.5" />
                存为精选段
              </button>
            </div>

            {/* LUT & Scope Controls */}
            <div className="flex items-center gap-1.5 ml-auto flex-wrap">
              <button
                onClick={() => setLutEnabled((v) => !v)}
                className={`px-2.5 py-1 rounded text-xs font-medium border ${
                  lutEnabled
                    ? 'bg-amber-500/20 border-amber-500/50 text-amber-300'
                    : 'bg-zinc-800 border-zinc-700 text-zinc-400'
                }`}
              >
                {lutEnabled ? 'LUT 还原: 开' : 'LUT 还原: 关'}
              </button>
              <button
                onClick={() => setSplitWipe((w) => !w)}
                className={`px-2 py-1 rounded text-xs border flex items-center gap-1 ${
                  splitWipe
                    ? 'bg-amber-500/20 border-amber-500/50 text-amber-300'
                    : 'bg-zinc-800 border-zinc-700 text-zinc-300'
                }`}
                title="原灰片 vs 还原滑块对比 (W)"
              >
                <Columns2 className="w-3.5 h-3.5" />
                分屏对比
              </button>
              <button
                onClick={() => setFalseColor((f) => !f)}
                className={`px-2 py-1 rounded text-xs border flex items-center gap-1 ${
                  falseColor
                    ? 'bg-emerald-500/20 border-emerald-500/50 text-emerald-300'
                    : 'bg-zinc-800 border-zinc-700 text-zinc-300'
                }`}
                title="IRE 伪彩曝光监视器 (C)"
              >
                <Eye className="w-3.5 h-3.5" />
                伪彩曝光
              </button>
              <select
                value={clip.assigned_lut || ''}
                onChange={(e) => patch({ assigned_lut: e.target.value })}
                className="bg-zinc-900 border border-zinc-700 rounded px-2 py-1 text-xs text-zinc-200 max-w-[200px]"
              >
                <option value="">无 LUT (直出)</option>
                {luts.map((l) => (
                  <option key={l.filename} value={l.filename}>
                    {l.category === 'custom' ? '[自定义] ' : ''}
                    {l.title}
                  </option>
                ))}
              </select>
              <input
                type="range"
                min={0}
                max={100}
                value={Math.round(lutIntensity * 100)}
                onChange={(e) => setLutIntensity(Number(e.target.value) / 100)}
                className="w-16 accent-amber-500"
                title={`LUT 强度 ${Math.round(lutIntensity * 100)}%`}
              />
              <input
                ref={lutUploadRef}
                type="file"
                accept=".cube"
                className="hidden"
                onChange={async (e) => {
                  const file = e.target.files?.[0]
                  if (!file) return
                  try {
                    const res = await api.uploadLut(file)
                    onLutsReload()
                    await patch({ assigned_lut: res.filename })
                    setStatusMsg(`已导入并应用自定义 LUT: ${res.filename}`)
                  } catch (err: any) {
                    setStatusMsg(err.message)
                  }
                }}
              />
              <button
                onClick={() => lutUploadRef.current?.click()}
                className="px-2 py-1 rounded bg-zinc-800 hover:bg-zinc-700 text-xs text-zinc-300 flex items-center gap-1"
                title="导入你自己的 .cube LUT 文件"
              >
                <Upload className="w-3.5 h-3.5" />
                导入 .cube
              </button>
            </div>
          </div>

          {/* Interactive QC Timeline + Waveform Scrub Bar */}
          <div className="bg-[#12151b] p-3 rounded-lg border border-zinc-800 flex flex-col gap-2">
            <div className="flex items-center justify-between text-[11px] text-zinc-400">
              <span>质量体检热力条（绿=稳定清晰 · 黄=偏软/运镜 · 红=抖动/失焦/过曝）& 音频波形</span>
              <span className="font-mono text-zinc-500">快捷键: Space播放 · J/K/L变速 · I/O入出点 · W对比 · C伪彩 · 1/2/3评级 · F收藏 · X废片</span>
            </div>

            <div
              className="relative h-16 bg-zinc-950 rounded border border-zinc-800 cursor-pointer overflow-hidden"
              onClick={(e) => {
                const rect = e.currentTarget.getBoundingClientRect()
                const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)))
                seekTo(pct * totalDur)
              }}
            >
              {/* Top strip: QC Timeline Blocks */}
              <div className="absolute top-0 left-0 right-0 h-5 flex">
                {(clip.qc_timeline || []).map((pt, idx) => (
                  <div
                    key={idx}
                    className={`flex-1 border-r border-black/20 ${
                      pt.status === 'good'
                        ? 'bg-emerald-500/75'
                        : pt.status === 'warn'
                          ? 'bg-amber-400/75'
                          : 'bg-rose-500/85'
                    }`}
                    title={`${formatDuration(pt.t)} | 清晰:${pt.sharpness} 稳定:${pt.stability} 曝光:${pt.exposure} IRE:${pt.luma_ire}% ${pt.flags.join(',')}`}
                  />
                ))}
              </div>

              {/* Bottom strip: Audio Waveform */}
              <div className="absolute top-6 bottom-1 left-0 right-0 flex items-end gap-px px-0.5">
                {(clip.waveform || []).map((amp, i) => (
                  <div
                    key={i}
                    className="flex-1 bg-sky-500/50 rounded-t-sm"
                    style={{ height: `${Math.max(6, Math.round(amp * 100))}%` }}
                  />
                ))}
              </div>

              {/* Saved Manual Subclips overlay */}
              {manualSubclips.map((sc) => (
                <div
                  key={sc.id}
                  className="absolute top-0 bottom-0 bg-amber-400/20 border-x border-amber-400 pointer-events-none"
                  style={{
                    left: `${(sc.start_sec / totalDur) * 100}%`,
                    width: `${Math.max(0.8, ((sc.end_sec - sc.start_sec) / totalDur) * 100)}%`,
                  }}
                />
              ))}

              {/* Active I/O range */}
              {(inPt !== null || outPt !== null) && (
                <div
                  className="absolute top-0 bottom-0 bg-sky-400/20 border-x-2 border-sky-400 pointer-events-none"
                  style={{
                    left: `${((inPt ?? 0) / totalDur) * 100}%`,
                    width: `${Math.max(0.5, (((outPt ?? totalDur) - (inPt ?? 0)) / totalDur) * 100)}%`,
                  }}
                />
              )}

              {/* Playhead */}
              <div
                className="absolute top-0 bottom-0 w-0.5 bg-white shadow-[0_0_8px_#fff] pointer-events-none"
                style={{ left: `${(currentTime / totalDur) * 100}%` }}
              />
            </div>

            {statusMsg && <div className="text-xs text-amber-300">{statusMsg}</div>}
          </div>
        </div>

        {/* Right: Technical Inspector, Ratings, Subclips & Transcript */}
        <div className="w-full lg:w-[360px] border-t lg:border-t-0 lg:border-l border-zinc-800 bg-[#0e1116] p-4 overflow-y-auto flex flex-col gap-4 shrink-0">
          {/* Quick Triage Actions */}
          <div className="flex flex-col gap-2">
            <div className="text-xs font-semibold text-zinc-400 uppercase tracking-wider">快速定级与标记</div>
            <div className="grid grid-cols-4 gap-1.5">
              {(['A', 'B', 'C', 'REJECT'] as const).map((t) => (
                <button
                  key={t}
                  onClick={() => patch({ tier: t, is_rejected: t === 'REJECT' })}
                  className={`py-1.5 rounded text-xs font-mono font-semibold border transition-colors ${
                    clip.tier === t
                      ? t === 'REJECT'
                        ? 'bg-rose-600 border-rose-400 text-white'
                        : 'bg-amber-500 border-amber-400 text-zinc-950'
                      : 'bg-zinc-900 border-zinc-700 text-zinc-300 hover:border-zinc-500'
                  }`}
                >
                  {t === 'REJECT' ? '废片' : `${t}级`}
                </button>
              ))}
            </div>
            <div className="flex gap-2">
              <button
                onClick={() => patch({ is_favorite: !clip.is_favorite, ...(clip.is_favorite ? {} : { is_rejected: false }) })}
                className={`flex-1 py-1.5 rounded text-xs border flex items-center justify-center gap-1 ${
                  clip.is_favorite
                    ? 'bg-amber-500/20 border-amber-400 text-amber-300'
                    : 'bg-zinc-900 border-zinc-700 text-zinc-300'
                }`}
              >
                <Star className={`w-3.5 h-3.5 ${clip.is_favorite ? 'fill-amber-400' : ''}`} />
                {clip.is_favorite ? '已收藏精选' : '标记收藏 (F)'}
              </button>
              {clip.embedded_at && (
                <button
                  onClick={() => {
                    onClose()
                    onFindSimilar(clip.id)
                  }}
                  className="px-3 py-1.5 rounded text-xs bg-sky-500/15 border border-sky-500/40 text-sky-300 hover:bg-sky-500/25 flex items-center gap-1"
                >
                  <Sparkles className="w-3.5 h-3.5" />
                  找相似镜头
                </button>
              )}
            </div>
          </div>

          {/* Log Profile Switcher */}
          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-semibold text-zinc-400">灰片色彩曲线 (Log Profile)</label>
            <select
              value={clip.log_profile}
              onChange={(e) => patch({ log_profile: e.target.value })}
              className="bg-zinc-900 border border-zinc-700 rounded px-2.5 py-1.5 text-xs text-zinc-200"
            >
              {logProfiles.map((p) => (
                <option key={p.name} value={p.name}>
                  {p.name} (中灰 {p.mid_gray_ire}% IRE)
                </option>
              ))}
            </select>
          </div>

          {/* Quality Telemetry */}
          <div className="bg-zinc-900/70 rounded-lg p-3 border border-zinc-800 flex flex-col gap-2">
            <div className="flex justify-between items-center text-xs">
              <span className="font-semibold text-zinc-300">灰片体检报告</span>
              <span className="font-mono text-amber-300">综合 {clip.overall_score ?? '-'} 分</span>
            </div>
            <div className="grid grid-cols-3 gap-2 text-center font-mono text-xs">
              <div className="bg-zinc-950 p-2 rounded border border-zinc-800">
                <div className="text-[10px] text-zinc-500">清晰度</div>
                <div className="text-sm font-semibold text-emerald-400">{clip.sharpness_score ?? '-'}</div>
              </div>
              <div className="bg-zinc-950 p-2 rounded border border-zinc-800">
                <div className="text-[10px] text-zinc-500">稳定性</div>
                <div className="text-sm font-semibold text-sky-400">{clip.stability_score ?? '-'}</div>
              </div>
              <div className="bg-zinc-950 p-2 rounded border border-zinc-800">
                <div className="text-[10px] text-zinc-500">曝光度</div>
                <div className="text-sm font-semibold text-violet-400">{clip.exposure_score ?? '-'}</div>
              </div>
            </div>
            {junkSegs.length > 0 && (
              <div className="flex flex-col gap-1 pt-1">
                <div className="text-[11px] text-rose-400 font-medium">检测到的问题片段（点击跳转）：</div>
                <div className="flex flex-wrap gap-1">
                  {junkSegs.map((s) => (
                    <button
                      key={s.id}
                      onClick={() => seekTo(s.start_sec)}
                      className="px-1.5 py-0.5 rounded bg-rose-500/15 border border-rose-500/30 text-[10px] font-mono text-rose-300 hover:bg-rose-500/25"
                    >
                      {formatDuration(s.start_sec)}-{formatDuration(s.end_sec)} {s.reason}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Saved Manual Subclips */}
          <div className="flex flex-col gap-1.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-zinc-400 flex items-center gap-1">
                <Scissors className="w-3.5 h-3.5" />
                手动入出点精选段 ({manualSubclips.length})
              </span>
            </div>
            <div className="flex gap-1.5">
              <input
                value={subLabel}
                onChange={(e) => setSubLabel(e.target.value)}
                placeholder="片段标签..."
                className="flex-1 bg-zinc-900 border border-zinc-700 rounded px-2 py-1 text-xs text-zinc-200"
              />
              <button
                onClick={saveSubclip}
                className="px-2.5 py-1 rounded bg-sky-600 hover:bg-sky-500 text-xs text-white"
              >
                保存
              </button>
            </div>
            {manualSubclips.map((sc) => (
              <div
                key={sc.id}
                className="flex items-center justify-between px-2.5 py-1.5 rounded bg-zinc-900 border border-zinc-800 text-xs"
              >
                <button onClick={() => seekTo(sc.start_sec)} className="text-left hover:text-amber-300 truncate">
                  <span className="font-mono text-amber-300 mr-1.5">
                    {formatDuration(sc.start_sec)}-{formatDuration(sc.end_sec)}
                  </span>
                  <span className="text-zinc-200">{sc.label}</span>
                </button>
                <button
                  onClick={async () => {
                    await api.deleteSegment(sc.id)
                    await loadClip()
                  }}
                  className="text-zinc-500 hover:text-rose-400 ml-2"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            ))}
          </div>

          {/* Transcript Lines if available */}
          {clip.transcripts && clip.transcripts.length > 0 && (
            <div className="flex flex-col gap-1.5">
              <div className="text-xs font-semibold text-zinc-400">语音文稿 ({clip.transcripts.length} 句)</div>
              <div className="max-h-48 overflow-y-auto flex flex-col gap-1 pr-1">
                {clip.transcripts.map((t) => (
                  <button
                    key={t.id}
                    onClick={() => seekTo(t.start_sec)}
                    className={`text-left p-2 rounded border text-xs transition-colors ${
                      currentTime >= t.start_sec && currentTime <= t.end_sec
                        ? 'bg-sky-500/20 border-sky-500/50 text-white'
                        : 'bg-zinc-900/70 border-zinc-800 text-zinc-300 hover:border-zinc-600'
                    }`}
                  >
                    <span className="font-mono text-[10px] text-sky-400 mr-1.5">{formatDuration(t.start_sec)}</span>
                    {t.text}
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* Notes & Tech Meta */}
          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-semibold text-zinc-400">剪辑备注</label>
            <textarea
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              onBlur={() => patch({ notes })}
              rows={2}
              placeholder="写下镜头备注（会自动导出到 PR 标记）..."
              className="bg-zinc-900 border border-zinc-700 rounded p-2 text-xs text-zinc-200 resize-none"
            />
          </div>

          <div className="text-[11px] font-mono text-zinc-500 space-y-0.5 border-t border-zinc-800 pt-2">
            <div>相机: {clip.camera_make || '未知'} {clip.camera_model}</div>
            <div>编码: {clip.codec} ({clip.pix_fmt}) · {clip.audio_channels}ch {clip.audio_sample_rate}Hz</div>
            <div>大小: {formatBytes(clip.file_size)} · 卡号: {clip.card_name}</div>
            <div className="break-all text-zinc-600">{clip.file_path}</div>
          </div>
        </div>
      </div>
    </div>
  )
}
