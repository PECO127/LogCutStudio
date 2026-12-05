import React, { useEffect, useState } from 'react'
import {
  CheckSquare,
  Cpu,
  Download,
  FileCode2,
  FolderOpen,
  Layers,
  Mic,
  Play,
  Scissors,
  Search,
  Sparkles,
  Square,
  Star,
  Video,
  Zap,
} from 'lucide-react'
import type {
  AutoCutResult,
  ClipItem,
  JobInfo,
  PremiereExportResult,
  SystemInfo,
  TranscriptItem,
  VisualSearchHit,
} from '../types'
import { api, formatBytes, formatDuration } from '../api'

// ==================== 1. AI Visual Search & Multi-Take Compare ====================

interface VisualSearchPanelProps {
  projectId: string
  clips: ClipItem[]
  similarSourceId: string | null
  onClearSimilar: () => void
  onOpenClip: (clip: ClipItem, seekSec?: number) => void
  onQuickPatch: (clipId: string, patch: Record<string, any>) => void
  onStartVisionIndex: (force?: boolean) => void
}

const PRESET_QUERIES = [
  '人物特写',
  '空镜风景',
  '夜景暗光',
  '日落暖光',
  '城市建筑街道',
  '手部动作细节',
  '室内采访',
  '航拍全景',
]

export const VisualSearchPanel: React.FC<VisualSearchPanelProps> = ({
  projectId,
  clips,
  similarSourceId,
  onClearSimilar,
  onOpenClip,
  onQuickPatch,
  onStartVisionIndex,
}) => {
  const [query, setQuery] = useState('')
  const [hits, setHits] = useState<VisualSearchHit[]>([])
  const [similarHits, setSimilarHits] = useState<any[]>([])
  const [searching, setSearching] = useState(false)
  const [err, setErr] = useState('')

  const clipMap = new Map(clips.map((c) => [c.id, c]))
  const embeddedCount = clips.filter((c) => c.embedded_at).length

  // Group multi-takes
  const takeGroups = new Map<string, ClipItem[]>()
  for (const c of clips) {
    if (c.take_group_id) {
      const list = takeGroups.get(c.take_group_id) || []
      list.push(c)
      takeGroups.set(c.take_group_id, list)
    }
  }

  const runSearch = async (qStr?: string) => {
    const q = (qStr ?? query).trim()
    if (!q) return
    setQuery(q)
    onClearSimilar()
    setSearching(true)
    setErr('')
    try {
      const res = await api.visualSearch(projectId, q, 30)
      setHits(res.results)
    } catch (e: any) {
      setErr(e.message)
    } finally {
      setSearching(false)
    }
  }

  useEffect(() => {
    if (!similarSourceId) {
      setSimilarHits([])
      return
    }
    setSearching(true)
    api
      .similarClips(projectId, similarSourceId)
      .then((res) => setSimilarHits(res.results))
      .catch((e) => setErr(e.message))
      .finally(() => setSearching(false))
  }, [projectId, similarSourceId])

  const similarSrc = similarSourceId ? clipMap.get(similarSourceId) : null

  return (
    <div className="flex flex-col gap-5">
      {/* Search Header */}
      <div className="bg-[#12151b] border border-zinc-800 rounded-xl p-4 flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-zinc-100 flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-sky-400" />
              本地 GPU 中文视觉搜画面 (SigLIP 2 · 基于 Rec.709 还原帧)
            </h2>
            <p className="text-xs text-zinc-400 mt-0.5">
              已索引 {embeddedCount} / {clips.length} 条素材的关键帧。先还原灰片再建视觉索引，光线/色调/景别搜索准确度大幅提升。
            </p>
          </div>
          <div className="flex gap-2">
            <button
              onClick={() => onStartVisionIndex(false)}
              className="px-3 py-1.5 rounded-lg bg-sky-600 hover:bg-sky-500 text-xs font-medium text-white flex items-center gap-1.5"
            >
              <Cpu className="w-3.5 h-3.5" />
              {embeddedCount < clips.length ? '开始 GPU 视觉索引' : '增量索引新素材'}
            </button>
          </div>
        </div>

        <div className="flex gap-2">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-zinc-500 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && runSearch()}
              placeholder="输入想找的画面（支持中英文），例如：逆光人物特写、海边日落空镜、夜景车流、手部倒咖啡..."
              className="w-full bg-zinc-950 border border-zinc-700 focus:border-sky-500 rounded-lg pl-9 pr-3 py-2 text-sm text-zinc-100 outline-none"
            />
          </div>
          <button
            onClick={() => runSearch()}
            disabled={searching}
            className="px-5 py-2 rounded-lg bg-amber-500 hover:bg-amber-400 disabled:opacity-50 text-zinc-950 font-semibold text-sm"
          >
            {searching ? '检索中...' : '搜画面'}
          </button>
        </div>

        <div className="flex flex-wrap gap-1.5">
          <span className="text-[11px] text-zinc-500 mr-1 self-center">快捷词:</span>
          {PRESET_QUERIES.map((pq) => (
            <button
              key={pq}
              onClick={() => runSearch(pq)}
              className="px-2.5 py-1 rounded-full bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-xs text-zinc-300"
            >
              {pq}
            </button>
          ))}
        </div>
        {err && <div className="text-xs text-rose-400">{err}</div>}
      </div>

      {/* Similar Shot Results */}
      {similarSrc && (
        <div className="bg-[#12151b] border border-sky-500/40 rounded-xl p-4 flex flex-col gap-3">
          <div className="flex items-center justify-between">
            <div className="text-sm font-semibold text-sky-300">
              与「{similarSrc.file_name}」画面最相似的镜头 ({similarHits.length})
            </div>
            <button onClick={onClearSimilar} className="text-xs text-zinc-400 hover:text-zinc-200">
              清除
            </button>
          </div>
          <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-5 gap-3">
            {similarHits.map((sh) => {
              const c = clipMap.get(sh.clip_id)
              if (!c) return null
              return (
                <div
                  key={sh.clip_id}
                  onClick={() => onOpenClip(c)}
                  className="rounded-lg bg-zinc-950 border border-zinc-800 hover:border-sky-500/60 overflow-hidden cursor-pointer"
                >
                  <div className="relative aspect-video bg-black">
                    <img src={`/api/media/thumb/${c.id}`} className="w-full h-full object-cover" />
                    <span className="absolute top-1.5 right-1.5 px-1.5 py-0.5 rounded bg-sky-600/90 text-white text-[10px] font-mono">
                      相似度 {sh.match_pct}%
                    </span>
                  </div>
                  <div className="p-2 text-xs truncate text-zinc-200">{c.file_name}</div>
                </div>
              )
            })}
          </div>
        </div>
      )}

      {/* Visual Search Results with Exact Timestamps */}
      {hits.length > 0 && (
        <div className="flex flex-col gap-3">
          <div className="text-xs font-semibold text-zinc-400">
            匹配结果 ({hits.length} 条素材，点击下方时间点直接跳至对应秒数预览)
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
            {hits.map((h) => {
              const c = clipMap.get(h.clip_id)
              if (!c) return null
              return (
                <div
                  key={h.clip_id}
                  className="bg-[#12151b] border border-zinc-800 hover:border-zinc-600 rounded-xl overflow-hidden flex flex-col"
                >
                  <div
                    onClick={() => onOpenClip(c, h.best_timestamp)}
                    className="relative aspect-video bg-black cursor-pointer group"
                  >
                    <img
                      src={
                        h.moments[0]?.image_path
                          ? `/api/media/file?path=${encodeURIComponent(h.moments[0].image_path)}`
                          : `/api/media/thumb/${c.id}`
                      }
                      className="w-full h-full object-cover"
                    />
                    <span className="absolute top-2 left-2 px-2 py-0.5 rounded bg-amber-500 text-zinc-950 text-xs font-mono font-bold">
                      匹配 {h.match_pct}%
                    </span>
                    <span className="absolute bottom-2 right-2 px-1.5 py-0.5 rounded bg-black/80 text-zinc-200 text-xs font-mono">
                      最佳画面 {formatDuration(h.best_timestamp)}
                    </span>
                  </div>
                  <div className="p-3 flex flex-col gap-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-medium text-zinc-100 truncate">{c.file_name}</span>
                      <span className="text-[10px] font-mono text-zinc-400">
                        {c.tier === 'REJECT' ? '废片' : c.tier === 'PENDING' ? '未检' : `${c.tier}级`}
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {h.moments.map((m) => (
                        <button
                          key={m.keyframe_id}
                          onClick={() => onOpenClip(c, m.timestamp_sec)}
                          className="px-2 py-0.5 rounded bg-zinc-900 hover:bg-amber-500/20 border border-zinc-700 hover:border-amber-500/50 text-[11px] font-mono text-amber-300 flex items-center gap-1"
                        >
                          <Play className="w-2.5 h-2.5" />
                          {formatDuration(m.timestamp_sec)}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      )}

      {/* Multi-Take Side-by-Side Comparison */}
      <div className="bg-[#12151b] border border-zinc-800 rounded-xl p-4 flex flex-col gap-3">
        <div className="flex items-center justify-between">
          <div>
            <h3 className="text-sm font-semibold text-zinc-100 flex items-center gap-2">
              <Layers className="w-4 h-4 text-violet-400" />
              同场景多条 (Multi-Take) 自动聚类对比 ({takeGroups.size} 组)
            </h3>
            <p className="text-xs text-zinc-400 mt-0.5">
              自动把重复拍了多条的相同机位归为一组，直接对比清晰度与稳定性，一键留下最好的一条。
            </p>
          </div>
        </div>

        {takeGroups.size === 0 ? (
          <div className="text-xs text-zinc-500 py-4 text-center border border-dashed border-zinc-800 rounded-lg">
            完成“GPU 视觉索引”后，系统会自动将高度相似的多条素材聚合成 Take 组。
          </div>
        ) : (
          <div className="flex flex-col gap-4">
            {Array.from(takeGroups.entries()).map(([gid, members]) => {
              const sorted = [...members].sort((a, b) => (b.overall_score || 0) - (a.overall_score || 0))
              return (
                <div key={gid} className="bg-zinc-950/70 border border-zinc-800 rounded-lg p-3 flex flex-col gap-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-mono font-semibold text-violet-300">
                      {gid} ({sorted.length} 条相似素材 · 已按综合质量降序排列)
                    </span>
                  </div>
                  <div className="grid grid-cols-2 md:grid-cols-4 gap-2.5">
                    {sorted.map((c, idx) => (
                      <div
                        key={c.id}
                        className={`rounded-lg border overflow-hidden bg-[#12151b] ${
                          idx === 0 ? 'border-emerald-500/60' : 'border-zinc-800'
                        }`}
                      >
                        <div className="relative aspect-video bg-black cursor-pointer" onClick={() => onOpenClip(c)}>
                          <img src={`/api/media/thumb/${c.id}`} className="w-full h-full object-cover" />
                          {idx === 0 && (
                            <span className="absolute top-1.5 left-1.5 px-1.5 py-0.5 rounded bg-emerald-600 text-white text-[10px] font-semibold">
                              推荐最佳
                            </span>
                          )}
                          <span className="absolute bottom-1.5 right-1.5 px-1.5 py-0.5 rounded bg-black/80 text-zinc-200 text-[10px] font-mono">
                            {Math.round(c.overall_score || 0)}分
                          </span>
                        </div>
                        <div className="p-2 flex flex-col gap-1">
                          <div className="text-xs truncate text-zinc-200">{c.file_name}</div>
                          <div className="text-[10px] font-mono text-zinc-400">
                            清晰:{Math.round(c.sharpness_score || 0)} · 稳定:{Math.round(c.stability_score || 0)} · 曝光:
                            {Math.round(c.exposure_score || 0)}
                          </div>
                          <div className="flex gap-1 pt-1">
                            <button
                              onClick={() => onQuickPatch(c.id, { is_favorite: true, is_rejected: false, tier: 'A' })}
                              className="flex-1 py-1 rounded bg-emerald-600/20 hover:bg-emerald-600/35 border border-emerald-500/40 text-[10px] text-emerald-300 flex items-center justify-center gap-0.5"
                            >
                              <Star className="w-2.5 h-2.5" />
                              保留精选
                            </button>
                            <button
                              onClick={() => onQuickPatch(c.id, { is_rejected: true, tier: 'REJECT' })}
                              className="px-2 py-1 rounded bg-rose-600/15 hover:bg-rose-600/30 border border-rose-500/30 text-[10px] text-rose-300"
                            >
                              淘汰
                            </button>
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}

// ==================== 2. Faster-Whisper Speech & Auto-Silence Cutter ====================

interface SpeechEditorPanelProps {
  projectId: string
  clips: ClipItem[]
  onOpenClip: (clip: ClipItem, seekSec?: number) => void
  onStartTranscribe: (modelSize: string, language: string) => void
  onExportSpeechXml: () => void
}

export const SpeechEditorPanel: React.FC<SpeechEditorPanelProps> = ({
  projectId,
  clips,
  onOpenClip,
  onStartTranscribe,
  onExportSpeechXml,
}) => {
  const [modelSize, setModelSize] = useState('small')
  const [language, setLanguage] = useState('zh')
  const [query, setQuery] = useState('')
  const [lines, setLines] = useState<TranscriptItem[]>([])
  const [selectedClipId, setSelectedClipId] = useState<string>(clips[0]?.id || '')
  const [thresholdDb, setThresholdDb] = useState(-35)
  const [minSilenceMs, setMinSilenceMs] = useState(450)
  const [padMs, setPadMs] = useState(140)
  const [autoCut, setAutoCut] = useState<AutoCutResult | null>(null)
  const [calcLoading, setCalcLoading] = useState(false)

  const clipMap = new Map(clips.map((c) => [c.id, c]))
  const transcribedCount = clips.filter((c) => c.transcribed_at).length

  const loadLines = async (q = query) => {
    const res = await api.searchTranscripts(projectId, q)
    setLines(res.results)
  }

  useEffect(() => {
    loadLines('')
  }, [projectId, transcribedCount])

  useEffect(() => {
    if (!selectedClipId && clips.length > 0) setSelectedClipId(clips[0].id)
  }, [clips, selectedClipId])

  const runAutoCutPreview = async () => {
    if (!selectedClipId) return
    setCalcLoading(true)
    try {
      const res = await api.autoCutPreview(selectedClipId, {
        threshold_db: thresholdDb,
        min_silence_ms: minSilenceMs,
        pad_before_ms: padMs,
        pad_after_ms: Math.round(padMs * 1.25),
        use_transcript_if_available: true,
      })
      setAutoCut(res)
    } finally {
      setCalcLoading(false)
    }
  }

  const toggleLine = async (item: TranscriptItem) => {
    const next = !item.included
    await api.patchTranscript(item.id, next)
    setLines((prev) => prev.map((x) => (x.id === item.id ? { ...x, included: next } : x)))
  }

  const keptSec = lines.filter((l) => l.included).reduce((acc, l) => acc + Math.max(0, l.end_sec - l.start_sec), 0)

  return (
    <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
      {/* Left 2 cols: Full-project Speech Search & Paper Edit */}
      <div className="xl:col-span-2 bg-[#12151b] border border-zinc-800 rounded-xl p-4 flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-zinc-100 flex items-center gap-2">
              <Mic className="w-4 h-4 text-emerald-400" />
              本地 Faster-Whisper 语音检索 & 文稿勾选粗剪
            </h2>
            <p className="text-xs text-zinc-400 mt-0.5">
              已转写 {transcribedCount} / {clips.length} 条素材。勾选需要的台词句子，直接导出 Premiere Pro 文稿拼剪时间线 + 同步 SRT 字幕！
            </p>
          </div>
          <div className="flex items-center gap-2">
            <select
              value={modelSize}
              onChange={(e) => setModelSize(e.target.value)}
              className="bg-zinc-900 border border-zinc-700 rounded px-2 py-1 text-xs text-zinc-200"
            >
              <option value="tiny">tiny (极速)</option>
              <option value="small">small (推荐·快且准)</option>
              <option value="medium">medium (高精度)</option>
              <option value="large-v3-turbo">large-v3-turbo (旗舰)</option>
            </select>
            <select
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              className="bg-zinc-900 border border-zinc-700 rounded px-2 py-1 text-xs text-zinc-200"
            >
              <option value="zh">中文</option>
              <option value="en">英文</option>
              <option value="auto">自动检测</option>
            </select>
            <button
              onClick={() => onStartTranscribe(modelSize, language)}
              className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-medium text-white"
            >
              批量语音转文字
            </button>
          </div>
        </div>

        <div className="flex gap-2">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-zinc-500 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && loadLines(query)}
              placeholder="搜台词关键词，跨所有素材秒级定位原话..."
              className="w-full bg-zinc-950 border border-zinc-700 rounded-lg pl-9 pr-3 py-1.5 text-sm text-zinc-100 outline-none focus:border-emerald-500"
            />
          </div>
          <button
            onClick={() => loadLines(query)}
            className="px-4 py-1.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-xs text-zinc-200"
          >
            搜索台词
          </button>
          <button
            onClick={onExportSpeechXml}
            className="px-4 py-1.5 rounded-lg bg-amber-500 hover:bg-amber-400 text-xs font-semibold text-zinc-950"
          >
            导出已勾选文稿到 PR XML ({formatDuration(keptSec)})
          </button>
        </div>

        {lines.length === 0 ? (
          <div className="py-12 text-center text-xs text-zinc-500 border border-dashed border-zinc-800 rounded-lg">
            暂无语音文稿。点击右上角“批量语音转文字”开始本地 GPU/CPU 识别（口播、采访、纪录片素材提效神器）。
          </div>
        ) : (
          <div className="max-h-[540px] overflow-y-auto flex flex-col gap-1.5 pr-1">
            {lines.map((l) => {
              const c = clipMap.get(l.clip_id)
              return (
                <div
                  key={l.id}
                  className={`flex items-start gap-2.5 p-2.5 rounded-lg border transition-colors ${
                    l.included
                      ? 'bg-zinc-950/90 border-zinc-800 hover:border-zinc-600'
                      : 'bg-zinc-950/30 border-zinc-900 opacity-50'
                  }`}
                >
                  <button
                    onClick={() => toggleLine(l)}
                    className="mt-0.5 text-emerald-400 hover:text-emerald-300 shrink-0"
                    title={l.included ? '取消勾选（粗剪将跳过此句）' : '勾选保留此句'}
                  >
                    {l.included ? <CheckSquare className="w-4 h-4" /> : <Square className="w-4 h-4 text-zinc-600" />}
                  </button>
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2 text-[11px] font-mono text-zinc-400 mb-0.5">
                      <span className="text-sky-400 truncate max-w-[180px]">{l.file_name || c?.file_name}</span>
                      <span>
                        {formatDuration(l.start_sec)} → {formatDuration(l.end_sec)}
                      </span>
                    </div>
                    <div className={`text-sm ${l.included ? 'text-zinc-100' : 'line-through text-zinc-500'}`}>
                      {l.text}
                    </div>
                  </div>
                  {c && (
                    <button
                      onClick={() => onOpenClip(c, l.start_sec)}
                      className="px-2 py-1 rounded bg-zinc-800 hover:bg-zinc-700 text-[11px] text-zinc-300 shrink-0 flex items-center gap-1"
                    >
                      <Play className="w-3 h-3" />
                      播放
                    </button>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </div>

      {/* Right col: Auto-Silence / Dead-Air Cutter Preview */}
      <div className="bg-[#12151b] border border-zinc-800 rounded-xl p-4 flex flex-col gap-3">
        <div>
          <h3 className="text-sm font-semibold text-zinc-100 flex items-center gap-2">
            <Scissors className="w-4 h-4 text-amber-400" />
            一键去气口 / 自动剪停顿预览
          </h3>
          <p className="text-xs text-zinc-400 mt-0.5">
            不跑语音识别也能直接按音频响度精准切掉空停顿与气口，导出无损 PR 时间线。
          </p>
        </div>

        <div className="flex flex-col gap-2 text-xs">
          <label className="text-zinc-400">选择试算素材</label>
          <select
            value={selectedClipId}
            onChange={(e) => setSelectedClipId(e.target.value)}
            className="bg-zinc-950 border border-zinc-700 rounded-lg px-2.5 py-2 text-xs text-zinc-200"
          >
            {clips.map((c) => (
              <option key={c.id} value={c.id}>
                {c.file_name} ({formatDuration(c.duration)})
              </option>
            ))}
          </select>

          <div className="pt-1">
            <div className="flex justify-between text-zinc-400 mb-1">
              <span>静音阈值</span>
              <span className="font-mono text-amber-300">{thresholdDb} dB</span>
            </div>
            <input
              type="range"
              min={-55}
              max={-18}
              value={thresholdDb}
              onChange={(e) => setThresholdDb(Number(e.target.value))}
              className="w-full accent-amber-500"
            />
          </div>

          <div>
            <div className="flex justify-between text-zinc-400 mb-1">
              <span>最短静音长度（大于此值才剪）</span>
              <span className="font-mono text-amber-300">{minSilenceMs} ms</span>
            </div>
            <input
              type="range"
              min={200}
              max={1500}
              step={50}
              value={minSilenceMs}
              onChange={(e) => setMinSilenceMs(Number(e.target.value))}
              className="w-full accent-amber-500"
            />
          </div>

          <div>
            <div className="flex justify-between text-zinc-400 mb-1">
              <span>说话前后留白 Padding（防吞字）</span>
              <span className="font-mono text-amber-300">{padMs} ms</span>
            </div>
            <input
              type="range"
              min={40}
              max={400}
              step={20}
              value={padMs}
              onChange={(e) => setPadMs(Number(e.target.value))}
              className="w-full accent-amber-500"
            />
          </div>

          <button
            onClick={runAutoCutPreview}
            disabled={calcLoading || !selectedClipId}
            className="mt-2 py-2 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-zinc-100 font-medium"
          >
            {calcLoading ? '计算中...' : '试算去气口效果'}
          </button>
        </div>

        {autoCut && (
          <div className="bg-zinc-950 border border-zinc-800 rounded-lg p-3 flex flex-col gap-2 text-xs">
            <div className="grid grid-cols-3 gap-2 text-center font-mono">
              <div>
                <div className="text-[10px] text-zinc-500">原时长</div>
                <div className="text-zinc-200">{formatDuration(autoCut.duration)}</div>
              </div>
              <div>
                <div className="text-[10px] text-zinc-500">保留有效</div>
                <div className="text-emerald-400">{formatDuration(autoCut.kept_sec)}</div>
              </div>
              <div>
                <div className="text-[10px] text-zinc-500">剪掉停顿</div>
                <div className="text-amber-300">
                  -{autoCut.saved_pct}%
                </div>
              </div>
            </div>
            <div className="text-[11px] text-zinc-400">
              共切分 {autoCut.keep.length} 段有效人声，去除 {autoCut.cut.length} 处停顿气口。
            </div>
            {/* Mini visual timeline */}
            <div className="h-4 bg-rose-950/60 rounded overflow-hidden relative border border-zinc-800">
              {autoCut.keep.map((k, idx) => (
                <div
                  key={idx}
                  className="absolute top-0 bottom-0 bg-emerald-500/80"
                  style={{
                    left: `${(k.start_sec / Math.max(0.1, autoCut.duration)) * 100}%`,
                    width: `${Math.max(1, ((k.end_sec - k.start_sec) / Math.max(0.1, autoCut.duration)) * 100)}%`,
                  }}
                />
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

// ==================== 3. RTX 5080 NVENC Hardware Proxy Factory ====================

interface ProxyFactoryPanelProps {
  projectId: string
  clips: ClipItem[]
  selectedIds: Set<string>
  systemInfo: SystemInfo | null
  onJobStarted: (job: JobInfo) => void
}

export const ProxyFactoryPanel: React.FC<ProxyFactoryPanelProps> = ({
  projectId,
  clips,
  selectedIds,
  systemInfo,
  onJobStarted,
}) => {
  const [scope, setScope] = useState<'usable' | 'all' | 'selected'>('usable')
  const [preset, setPreset] = useState<'nvenc_h264_fast' | 'nvenc_hevc_compact' | 'prores_proxy'>('nvenc_h264_fast')
  const [resHeight, setResHeight] = useState(720)
  const [burnLut, setBurnLut] = useState(true)
  const [burnTc, setBurnTc] = useState(false)
  const [outputDir, setOutputDir] = useState('')
  const [launching, setLaunching] = useState(false)

  const usableClips = clips.filter((c) => !(c.is_rejected || c.tier === 'REJECT'))
  const targetClips =
    scope === 'selected'
      ? clips.filter((c) => selectedIds.has(c.id))
      : scope === 'usable'
        ? usableClips
        : clips
  const doneCount = clips.filter((c) => c.proxy_status === 'DONE').length
  const totalSrcBytes = targetClips.reduce((s, c) => s + (c.file_size || 0), 0)

  const startBatch = async () => {
    if (targetClips.length === 0) return
    setLaunching(true)
    try {
      const job = await api.generateProxies(projectId, {
        clip_ids: scope === 'selected' ? targetClips.map((c) => c.id) : undefined,
        only_usable: scope === 'usable',
        output_dir: outputDir.trim() || undefined,
        preset,
        resolution_height: resHeight,
        burn_lut: burnLut,
        burn_timecode: burnTc,
      })
      onJobStarted(job)
    } finally {
      setLaunching(false)
    }
  }

  return (
    <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
      <div className="lg:col-span-2 bg-[#12151b] border border-zinc-800 rounded-xl p-5 flex flex-col gap-4">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-zinc-100 flex items-center gap-2">
              <Zap className="w-5 h-5 text-amber-400" />
              {systemInfo?.gpu_name ? systemInfo.gpu_name.replace('NVIDIA GeForce ', '') : 'NVENC'} 硬件极速代理工厂 (短 GOP + 自动内嵌灰片还原 LUT)
            </h2>
            <p className="text-xs text-zinc-400 mt-1">
              跳过废片、严格保留原始帧率 / 时间码 / 音频声道数（完美匹配 PR 挂载代理规范），用 NVIDIA 硬件编码器数倍实时生成代理。
            </p>
          </div>
          <span className="px-2.5 py-1 rounded-lg bg-emerald-500/15 border border-emerald-500/30 text-xs font-mono text-emerald-300 shrink-0">
            已完成 {doneCount} / {clips.length}
          </span>
        </div>

        {/* Scope */}
        <div className="grid grid-cols-3 gap-2.5">
          {[
            { id: 'usable', title: '仅可用素材（推荐）', desc: `跳过废片，共 ${usableClips.length} 条` },
            { id: 'all', title: '项目全部素材', desc: `共 ${clips.length} 条` },
            { id: 'selected', title: '仅已勾选素材', desc: `当前勾选 ${selectedIds.size} 条` },
          ].map((opt) => (
            <button
              key={opt.id}
              onClick={() => setScope(opt.id as any)}
              className={`p-3 rounded-lg border text-left transition-all ${
                scope === opt.id
                  ? 'bg-amber-500/15 border-amber-500 text-amber-200'
                  : 'bg-zinc-950 border-zinc-800 text-zinc-300 hover:border-zinc-600'
              }`}
            >
              <div className="text-xs font-semibold">{opt.title}</div>
              <div className="text-[11px] text-zinc-400 mt-0.5">{opt.desc}</div>
            </button>
          ))}
        </div>

        {/* Codec & Resolution */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-semibold text-zinc-300">代理编码预设</label>
            <select
              value={preset}
              onChange={(e) => setPreset(e.target.value as any)}
              className="bg-zinc-950 border border-zinc-700 rounded-lg px-3 py-2 text-xs text-zinc-100"
            >
              <option value="nvenc_h264_fast">NVENC H.264 极速剪辑版 (短GOP无B帧，PR丝滑倒放，.mp4)</option>
              <option value="nvenc_hevc_compact">NVENC HEVC 省空间版 (体积更小，.mp4)</option>
              <option value="prores_proxy">Apple ProRes 422 Proxy (传统影视专业全I帧，.mov)</option>
            </select>
          </div>

          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-semibold text-zinc-300">代理分辨率高度</label>
            <select
              value={resHeight}
              onChange={(e) => setResHeight(Number(e.target.value))}
              className="bg-zinc-950 border border-zinc-700 rounded-lg px-3 py-2 text-xs text-zinc-100"
            >
              <option value={540}>960×540 (超轻极速·适合 500G+ 多机位)</option>
              <option value={720}>1280×720 (黄金平衡·推荐)</option>
              <option value={1080}>1920×1080 (高清代理·审片级)</option>
            </select>
          </div>
        </div>

        {/* Killer Log Editor Toggles */}
        <div className="bg-zinc-950 border border-amber-500/30 rounded-lg p-3.5 flex flex-col gap-2.5">
          <label className="flex items-start gap-2.5 cursor-pointer">
            <input
              type="checkbox"
              checked={burnLut}
              onChange={(e) => setBurnLut(e.target.checked)}
              className="mt-0.5 accent-amber-500 w-4 h-4"
            />
            <div>
              <div className="text-xs font-semibold text-amber-300">
                代理内嵌 Rec.709 还原 LUT（灰片剪辑师必开！）
              </div>
              <div className="text-[11px] text-zinc-400 mt-0.5">
                开启后，生成的代理直接还原为正常色彩。在 PR 里开代理剪辑时完全无需挂 Lumetri，丝滑不掉帧也不伤眼；调色或导出时关闭代理，自动切回无损 10-bit 原始灰片！
              </div>
            </div>
          </label>

          <label className="flex items-start gap-2.5 cursor-pointer pt-1 border-t border-zinc-800/80">
            <input
              type="checkbox"
              checked={burnTc}
              onChange={(e) => setBurnTc(e.target.checked)}
              className="mt-0.5 accent-amber-500 w-4 h-4"
            />
            <div>
              <div className="text-xs font-medium text-zinc-200">画面左下角烧录文件名与时间码（审片样片模式）</div>
              <div className="text-[11px] text-zinc-500">适合发给导演/甲方选镜头看片，正常剪辑代理请保持关闭。</div>
            </div>
          </label>
        </div>

        {/* Output Path */}
        <div className="flex flex-col gap-1.5">
          <label className="text-xs text-zinc-400">代理输出目录（留空则默认存入 E 盘项目代理文件夹）</label>
          <div className="flex gap-2">
            <input
              value={outputDir}
              onChange={(e) => setOutputDir(e.target.value)}
              placeholder={systemInfo ? `${systemInfo.proxies_dir}\\${projectId}` : 'E:\\惊喜\\LogCutStudio\\data\\proxies'}
              className="flex-1 bg-zinc-950 border border-zinc-700 rounded-lg px-3 py-1.5 text-xs font-mono text-zinc-200"
            />
            <button
              onClick={async () => {
                const res = await api.browseFolder()
                if (!res.cancelled && res.path) setOutputDir(res.path)
              }}
              className="px-3 py-1.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-xs text-zinc-200"
            >
              选择目录
            </button>
          </div>
        </div>

        <div className="flex items-center justify-between pt-2 border-t border-zinc-800">
          <div className="text-xs text-zinc-400">
            本次待转码：<span className="text-zinc-100 font-mono font-semibold">{targetClips.length}</span> 条素材（原片共{' '}
            <span className="text-zinc-100 font-mono">{formatBytes(totalSrcBytes)}</span>）
          </div>
          <div className="flex gap-2">
            {systemInfo && (
              <button
                onClick={() => api.openPath(outputDir.trim() || systemInfo.proxies_dir)}
                className="px-3 py-2 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-xs text-zinc-200 flex items-center gap-1.5"
              >
                <FolderOpen className="w-3.5 h-3.5" />
                打开代理目录
              </button>
            )}
            <button
              onClick={startBatch}
              disabled={launching || targetClips.length === 0}
              className="px-5 py-2 rounded-lg bg-amber-500 hover:bg-amber-400 disabled:opacity-50 text-zinc-950 font-semibold text-xs flex items-center gap-1.5"
            >
              <Zap className="w-4 h-4" />
              {launching ? '启动中...' : '开始 GPU 批量生成代理'}
            </button>
          </div>
        </div>
      </div>

      {/* Right Guide Card */}
      <div className="bg-[#12151b] border border-zinc-800 rounded-xl p-5 flex flex-col gap-3">
        <h3 className="text-sm font-semibold text-zinc-100">如何把代理一键挂进 Premiere Pro？</h3>
        <ol className="text-xs text-zinc-300 space-y-2.5 list-decimal list-inside leading-relaxed">
          <li>
            先在“Premiere 导出”页面导出 XML 并拖进 PR 2026（此时项目里已按分级分好箱，全部指向 10-bit 原片）。
          </li>
          <li>
            在 PR 项目面板全选素材 → 右键 <span className="text-amber-300 font-mono">代理 (Proxy) → 附加代理 (Attach Proxies)</span>。
          </li>
          <li>
            选中第一条素材，指向本工具生成的 <span className="font-mono text-emerald-300">_Proxy.mp4</span>，勾选“自动重新链接其余素材”，PR 会按文件名+卡号文件夹自动批量匹配全部代理！
          </li>
          <li>
            或者直接运行配套脚本 <span className="font-mono text-sky-300">01_BatchAttachProxies.jsx</span> 一键递归挂载。
          </li>
        </ol>
        <div className="mt-auto p-3 rounded-lg bg-zinc-950 border border-zinc-800 text-[11px] text-zinc-400 leading-relaxed">
          <div className="text-amber-300 font-semibold mb-1">为什么比 Media Encoder 更顺手？</div>
          默认 H.264 代理 GOP 很长，倒放和拖动会卡顿。本工具针对 PR 强制设为 <span className="font-mono">GOP=12, 无 B 帧</span>，配合 NVIDIA NVENC 硬件编码，不仅转码快，剪辑拖动响应极快。
        </div>
      </div>
    </div>
  )
}

// ==================== 4. Premiere Pro 2026 Native Export Center ====================

interface PremiereExportPanelProps {
  projectId: string
  clips: ClipItem[]
  selectedIds: Set<string>
  systemInfo: SystemInfo | null
}

export const PremiereExportPanel: React.FC<PremiereExportPanelProps> = ({
  projectId,
  clips,
  selectedIds,
  systemInfo,
}) => {
  const [mode, setMode] = useState<'pancake_selects' | 'clean_selects' | 'organized_bins' | 'speech_rough_cut'>(
    'pancake_selects'
  )
  const [binStrategy, setBinStrategy] = useState<'tier' | 'log_profile' | 'camera' | 'tag' | 'take_group'>('tier')
  const [onlySelected, setOnlySelected] = useState(false)
  const [seqName, setSeqName] = useState('')
  const [exporting, setExporting] = useState(false)
  const [history, setHistory] = useState<PremiereExportResult[]>([])
  const [contactSheet, setContactSheet] = useState<{ html_path: string; html_filename: string; clip_count: number } | null>(null)
  const [edlRes, setEdlRes] = useState<{ edl_path: string; edl_filename: string; events: number } | null>(null)
  const [err, setErr] = useState('')

  const doExport = async () => {
    setExporting(true)
    setErr('')
    try {
      const res = await api.exportPremiere(projectId, {
        mode,
        bin_strategy: binStrategy,
        clip_ids: onlySelected && selectedIds.size > 0 ? Array.from(selectedIds) : undefined,
        sequence_name: seqName.trim() || undefined,
        include_bins: true,
      })
      setHistory((prev) => [res, ...prev])
    } catch (e: any) {
      setErr(e.message)
    } finally {
      setExporting(false)
    }
  }

  const modes = [
    {
      id: 'pancake_selects',
      title: '无损三轨筛片时间线 (Pancake · 强烈推荐)',
      badge: '最稳妥',
      desc: 'V2 放精选/收藏/手动入出点，V1 放稳定清晰可用段，V3（自动禁用状态）放抖动/失焦/过曝废段。零风险不丢帧，进 PR 按 Shift+E 随时救回任何片段！',
    },
    {
      id: 'clean_selects',
      title: '精华拉片粗剪线 (Clean Selects)',
      badge: '极速粗剪',
      desc: '直接剔除废片和抖动/失焦头尾，只把所有可用片段和你的手动入出点依次拼在 V1+A1，拖进 PR 立即可剪。',
    },
    {
      id: 'organized_bins',
      title: '纯智能分箱整理工程 (Organized Bins)',
      badge: '整理控',
      desc: '不建时间线，只按你选的分箱策略在 PR 自动建好文件夹 + 彩色素材标签 + 完整体检时间码标记（含 Log 曲线与推荐 LUT）。',
    },
    {
      id: 'speech_rough_cut',
      title: '口播去气口 / 文稿拼剪时间线 (+SRT)',
      badge: '口播/采访',
      desc: '按你在“语音文稿”勾选的句子（或自动去静音气口结果）直接拼出紧致粗剪时间线，并同步生成对齐的 .srt 字幕文件！',
    },
  ] as const

  return (
    <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
      <div className="lg:col-span-2 bg-[#12151b] border border-zinc-800 rounded-xl p-5 flex flex-col gap-4">
        <div>
          <h2 className="text-base font-semibold text-zinc-100 flex items-center gap-2">
            <Video className="w-5 h-5 text-amber-400" />
            Premiere Pro 2026 无缝导出中心 (FCP7 XMEML v5)
          </h2>
          <p className="text-xs text-zinc-400 mt-1">
            导出标准 XML 工程文件，直接拖入 Premiere Pro 2026 项目面板即可打开。100% 指向你的原始 10-bit 灰片，绝不重编码降画质。
          </p>
        </div>

        {/* 4 Export Mode Cards */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {modes.map((m) => (
            <button
              key={m.id}
              onClick={() => setMode(m.id)}
              className={`p-3.5 rounded-xl border text-left transition-all flex flex-col gap-1.5 ${
                mode === m.id
                  ? 'bg-amber-500/12 border-amber-500 ring-1 ring-amber-500/30'
                  : 'bg-zinc-950 border-zinc-800 hover:border-zinc-600'
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-zinc-100">{m.title}</span>
                <span className="px-1.5 py-0.5 rounded bg-zinc-800 text-[10px] text-amber-300 shrink-0">{m.badge}</span>
              </div>
              <p className="text-[11px] text-zinc-400 leading-relaxed">{m.desc}</p>
            </button>
          ))}
        </div>

        {/* Visual Track Diagram for Pancake Mode */}
        {mode === 'pancake_selects' && (
          <div className="bg-zinc-950 border border-zinc-800 rounded-lg p-3 font-mono text-[11px] space-y-1.5">
            <div className="text-zinc-400 mb-1">导出后的 Premiere Pro 时间线轨道结构预览：</div>
            <div className="flex items-center gap-2">
              <span className="w-8 text-rose-400">V3</span>
              <div className="flex-1 h-5 rounded bg-zinc-900 border border-dashed border-rose-500/40 flex items-center px-2 text-rose-300/70">
                [已禁用 Disabled] 抖动 / 甩镜 / 失焦 / 严重过曝废段（随时可 Shift+E 恢复）
              </div>
            </div>
            <div className="flex items-center gap-2">
              <span className="w-8 text-amber-400">V2</span>
              <div className="flex-1 h-5 rounded bg-amber-500/20 border border-amber-500/50 flex items-center px-2 text-amber-200">
                ★ A 级高分精选 / 收藏镜头 / 你的手动入出点片段
              </div>
            </div>
            <div className="flex items-center gap-2">
              <span className="w-8 text-emerald-400">V1</span>
              <div className="flex-1 h-5 rounded bg-emerald-500/20 border border-emerald-500/50 flex items-center px-2 text-emerald-200">
                常规稳定清晰可用片段（已按拍摄时间排序 + 音画自动链接）
              </div>
            </div>
          </div>
        )}

        {/* Options */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div className="flex flex-col gap-1">
            <label className="text-xs text-zinc-400">PR 自动分箱 (Bin) 规则</label>
            <select
              value={binStrategy}
              onChange={(e) => setBinStrategy(e.target.value as any)}
              className="bg-zinc-950 border border-zinc-700 rounded-lg px-3 py-2 text-xs text-zinc-100"
            >
              <option value="tier">按质量分级 (01_A级精选 / 02_B级可用 / 99_废片)</option>
              <option value="log_profile">按灰片色彩格式 (S-Log3 / V-Log / D-Log M...)</option>
              <option value="camera">按相机机位 / 存储卡号分箱</option>
              <option value="tag">按 AI 景别与场景标签 (特写 / 全景 / 夜景...)</option>
              <option value="take_group">按同场景多条 Take 组分箱</option>
            </select>
          </div>
          <div className="flex flex-col gap-1">
            <label className="text-xs text-zinc-400">自定义序列名称（可选）</label>
            <input
              value={seqName}
              onChange={(e) => setSeqName(e.target.value)}
              placeholder="留空自动按项目名+日期命名..."
              className="bg-zinc-950 border border-zinc-700 rounded-lg px-3 py-2 text-xs text-zinc-100"
            />
          </div>
        </div>

        <div className="flex items-center justify-between pt-2 border-t border-zinc-800">
          <label className="flex items-center gap-2 text-xs text-zinc-300 cursor-pointer">
            <input
              type="checkbox"
              checked={onlySelected}
              onChange={(e) => setOnlySelected(e.target.checked)}
              disabled={selectedIds.size === 0}
              className="accent-amber-500"
            />
            仅导出当前勾选的 {selectedIds.size} 条素材（不勾选则导出整个项目 {clips.length} 条）
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={async () => {
                try {
                  const res = await api.exportContactSheet(projectId)
                  setContactSheet(res)
                } catch (e: any) {
                  setErr(e.message)
                }
              }}
              disabled={clips.length === 0}
              className="px-3 py-2.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 disabled:opacity-50 text-zinc-200 font-medium text-xs"
              title="生成单个离线 HTML 文件，发微信给导演/甲方勾选镜头"
            >
              导演选片表 (HTML)
            </button>
            <button
              onClick={async () => {
                try {
                  const res = await api.exportEdl(projectId)
                  setEdlRes(res)
                } catch (e: any) {
                  setErr(e.message)
                }
              }}
              disabled={clips.length === 0}
              className="px-3 py-2.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 disabled:opacity-50 text-zinc-200 font-medium text-xs"
              title="导出通用 CMX 3600 EDL（兼容 PR 与达芬奇套底）"
            >
              导出 EDL (PR/达芬奇)
            </button>
            <button
              onClick={doExport}
              disabled={exporting || clips.length === 0}
              className="px-5 py-2.5 rounded-lg bg-amber-500 hover:bg-amber-400 disabled:opacity-50 text-zinc-950 font-semibold text-xs flex items-center gap-1.5"
            >
              <Download className="w-4 h-4" />
              {exporting ? '正在生成 XML...' : '一键导出 Premiere Pro XML'}
            </button>
          </div>
        </div>
        {err && <div className="text-xs text-rose-400">{err}</div>}
      </div>

      {/* Right: Export Results & Premiere JSX Scripts */}
      <div className="flex flex-col gap-4">
        <div className="bg-[#12151b] border border-zinc-800 rounded-xl p-4 flex flex-col gap-3">
          <h3 className="text-sm font-semibold text-zinc-100">本次导出记录</h3>
          {edlRes && (
            <div className="bg-zinc-950 border border-violet-500/40 rounded-lg p-3 text-xs space-y-1.5">
              <div className="font-mono font-semibold text-violet-300 break-all">{edlRes.edl_filename}</div>
              <div className="text-[11px] text-zinc-400">CMX 3600 EDL（{edlRes.events} 个剪辑事件，兼容 PR 与达芬奇套底）</div>
              <div className="flex gap-1.5 pt-1">
                <button
                  onClick={() => api.openPath(edlRes.edl_path)}
                  className="px-2.5 py-1 rounded bg-violet-600 hover:bg-violet-500 text-white font-semibold flex items-center gap-1"
                >
                  <FolderOpen className="w-3.5 h-3.5" />
                  定位 EDL
                </button>
                <a
                  href={`/api/exports/${encodeURIComponent(edlRes.edl_filename)}`}
                  download
                  className="px-2.5 py-1 rounded bg-zinc-800 hover:bg-zinc-700 text-zinc-200"
                >
                  下载
                </a>
              </div>
            </div>
          )}
          {contactSheet && (
            <div className="bg-zinc-950 border border-sky-500/40 rounded-lg p-3 text-xs space-y-1.5">
              <div className="font-mono font-semibold text-sky-300 break-all">{contactSheet.html_filename}</div>
              <div className="text-[11px] text-zinc-400">
                离线 Rec.709 选片表（含 {contactSheet.clip_count} 条内嵌还原缩略图，发微信可直接勾选复制清单）
              </div>
              <div className="flex gap-1.5 pt-1">
                <button
                  onClick={() => api.openPath(contactSheet.html_path)}
                  className="px-2.5 py-1 rounded bg-sky-600 hover:bg-sky-500 text-white font-semibold flex items-center gap-1"
                >
                  <FolderOpen className="w-3.5 h-3.5" />
                  定位 HTML
                </button>
                <a
                  href={`/api/exports/${encodeURIComponent(contactSheet.html_filename)}`}
                  download
                  className="px-2.5 py-1 rounded bg-zinc-800 hover:bg-zinc-700 text-zinc-200"
                >
                  下载
                </a>
              </div>
            </div>
          )}
          {history.length === 0 ? (
            <div className="text-xs text-zinc-500 py-4 text-center border border-dashed border-zinc-800 rounded-lg">
              点击“一键导出”后，可直接在文件夹定位 XML 文件并拖入 Premiere Pro。
            </div>
          ) : (
            <div className="flex flex-col gap-2.5">
              {history.map((h, i) => (
                <div key={i} className="bg-zinc-950 border border-emerald-500/40 rounded-lg p-3 text-xs space-y-1.5">
                  <div className="font-mono font-semibold text-emerald-300 break-all">{h.xml_filename}</div>
                  <div className="text-[11px] text-zinc-400">
                    {h.clip_count} 条素材 · {h.placed_segments} 个剪辑段 · 序列时长 {formatDuration(h.sequence_duration_sec)} ({h.sequence_fps}fps)
                  </div>
                  <div className="flex flex-wrap gap-1.5 pt-1">
                    <button
                      onClick={() => api.openPath(h.xml_path)}
                      className="px-2.5 py-1 rounded bg-amber-500 hover:bg-amber-400 text-zinc-950 font-semibold flex items-center gap-1"
                    >
                      <FolderOpen className="w-3.5 h-3.5" />
                      定位 XML（拖进 PR）
                    </button>
                    <a
                      href={`/api/exports/${encodeURIComponent(h.xml_filename)}`}
                      download
                      className="px-2.5 py-1 rounded bg-zinc-800 hover:bg-zinc-700 text-zinc-200 flex items-center gap-1"
                    >
                      <Download className="w-3.5 h-3.5" />
                      下载
                    </a>
                    {h.srt_filename && (
                      <a
                        href={`/api/exports/${encodeURIComponent(h.srt_filename)}`}
                        download
                        className="px-2.5 py-1 rounded bg-sky-600/25 border border-sky-500/40 text-sky-300 flex items-center gap-1"
                      >
                        下载 SRT 字幕
                      </a>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Premiere Scripts & LUTs Toolkit */}
        <div className="bg-[#12151b] border border-zinc-800 rounded-xl p-4 flex flex-col gap-2.5">
          <h3 className="text-sm font-semibold text-zinc-100 flex items-center gap-1.5">
            <FileCode2 className="w-4 h-4 text-sky-400" />
            附赠 Premiere 实用资产（全在 E 盘）
          </h3>
          <p className="text-xs text-zinc-400 leading-relaxed">
            所有内置 17 套科学级 33×33×33 灰片还原 <span className="font-mono text-amber-300">.cube LUT</span> 也可直接在 PR 的 Lumetri 颜色里加载使用；另外附赠 3 个 <span className="font-mono text-sky-300">.jsx</span> 自动化脚本（批量挂载代理、标准建箱、代理体检）。
          </p>
          {systemInfo && (
            <div className="flex flex-wrap gap-2 pt-1">
              <button
                onClick={() => api.openPath(`${systemInfo.app_root}\\luts\\builtin`)}
                className="px-3 py-1.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-xs text-zinc-200 flex items-center gap-1.5"
              >
                <FolderOpen className="w-3.5 h-3.5 text-amber-400" />
                打开 LUT 库目录
              </button>
              <button
                onClick={() => api.openPath(systemInfo.premiere_scripts_dir)}
                className="px-3 py-1.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-xs text-zinc-200 flex items-center gap-1.5"
              >
                <FolderOpen className="w-3.5 h-3.5 text-sky-400" />
                打开 PR 脚本目录
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
