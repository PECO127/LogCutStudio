import React, { useState } from 'react'
import { Check, Film, Flame, Layers, Star, Trash2, Zap } from 'lucide-react'
import type { ClipItem } from '../types'
import { formatBytes, formatDuration } from '../api'

interface ClipCardProps {
  clip: ClipItem
  selected: boolean
  onToggleSelect: (clipId: string) => void
  onOpen: (clip: ClipItem, seekSec?: number) => void
  onQuickPatch: (clipId: string, patch: Record<string, any>) => void
  onFindSimilar?: (clipId: string) => void
}

const TIER_STYLES: Record<string, string> = {
  A: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
  B: 'bg-sky-500/20 text-sky-300 border-sky-500/40',
  C: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
  REJECT: 'bg-rose-500/20 text-rose-300 border-rose-500/40',
  PENDING: 'bg-zinc-700/40 text-zinc-400 border-zinc-600/40',
}

export const ClipCard: React.FC<ClipCardProps> = ({
  clip,
  selected,
  onToggleSelect,
  onOpen,
  onQuickPatch,
  onFindSimilar,
}) => {
  const [hoverPct, setHoverPct] = useState<number | null>(null)
  const hasSprite = Boolean(clip.sprite_path)
  const hasThumb = Boolean(clip.thumb_path)
  const cols = clip.sprite_cols || 5
  const rows = clip.sprite_rows || 4
  const totalSlots = cols * rows

  const slotIdx = hoverPct !== null ? Math.min(totalSlots - 1, Math.floor(hoverPct * totalSlots)) : 0
  const col = slotIdx % cols
  const row = Math.floor(slotIdx / cols)
  const bgPosX = cols > 1 ? (col / (cols - 1)) * 100 : 0
  const bgPosY = rows > 1 ? (row / (rows - 1)) * 100 : 0

  const resTag =
    clip.height >= 2160 ? '4K' : clip.height >= 1440 ? '2.7K' : clip.height >= 1080 ? '1080p' : `${clip.height}p`
  const shortLog = clip.log_profile.split('/')[0].replace(' (标准色彩)', '').replace(' (通用灰片)', '').trim()
  const isRejected = clip.is_rejected || clip.tier === 'REJECT'

  return (
    <div
      className={`group relative rounded-lg border transition-all overflow-hidden flex flex-col bg-[#12151b] ${
        selected
          ? 'border-amber-500 ring-1 ring-amber-500/40'
          : isRejected
            ? 'border-rose-900/50 opacity-75 hover:opacity-100 hover:border-rose-600/60'
            : 'border-zinc-800/90 hover:border-zinc-600'
      }`}
    >
      {/* Thumbnail / Hover-Scrub Rec.709 Filmstrip */}
      <div
        className="relative aspect-video bg-zinc-950 cursor-pointer overflow-hidden"
        onMouseMove={(e) => {
          const rect = e.currentTarget.getBoundingClientRect()
          const pct = Math.max(0, Math.min(0.999, (e.clientX - rect.left) / Math.max(1, rect.width)))
          setHoverPct(pct)
        }}
        onMouseLeave={() => setHoverPct(null)}
        onClick={() => onOpen(clip, hoverPct !== null ? hoverPct * clip.duration : undefined)}
      >
        {hoverPct !== null && hasSprite ? (
          <div
            className="w-full h-full"
            style={{
              backgroundImage: `url(/api/media/sprite/${clip.id}?v=${clip.analyzed_at || 0})`,
              backgroundSize: `${cols * 100}% ${rows * 100}%`,
              backgroundPosition: `${bgPosX}% ${bgPosY}%`,
              backgroundRepeat: 'no-repeat',
            }}
          />
        ) : hasThumb ? (
          <img
            src={`/api/media/thumb/${clip.id}?v=${clip.analyzed_at || 0}`}
            alt={clip.file_name}
            loading="lazy"
            className="w-full h-full object-cover"
          />
        ) : (
          <div className="w-full h-full flex flex-col items-center justify-center text-zinc-600 gap-1">
            <Film className="w-6 h-6" />
            <span className="text-[11px]">待体检生成预览</span>
          </div>
        )}

        {/* Scrub Playhead Line */}
        {hoverPct !== null && (
          <>
            <div
              className="absolute top-0 bottom-0 w-0.5 bg-amber-400 pointer-events-none shadow-[0_0_6px_rgba(245,158,11,0.9)]"
              style={{ left: `${hoverPct * 100}%` }}
            />
            <div className="absolute bottom-2 left-2 px-1.5 py-0.5 rounded bg-black/80 text-[10px] font-mono text-amber-300 pointer-events-none">
              {formatDuration(hoverPct * clip.duration)} / {formatDuration(clip.duration)}
            </div>
          </>
        )}

        {/* Top-left: Checkbox + Tier */}
        <div className="absolute top-1.5 left-1.5 flex items-center gap-1.5 z-10">
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              onToggleSelect(clip.id)
            }}
            className={`w-5 h-5 rounded flex items-center justify-center border transition-colors ${
              selected
                ? 'bg-amber-500 border-amber-400 text-zinc-950'
                : 'bg-black/60 border-zinc-600/80 text-transparent group-hover:border-zinc-400'
            }`}
            title="选中素材"
          >
            <Check className="w-3.5 h-3.5 stroke-[3]" />
          </button>
          <span
            className={`px-1.5 py-0.5 rounded text-[10px] font-mono font-semibold border backdrop-blur-sm ${
              TIER_STYLES[clip.tier] || TIER_STYLES.PENDING
            }`}
          >
            {clip.tier === 'REJECT' ? '废片' : clip.tier === 'PENDING' ? '未检' : `${clip.tier}级`}
          </span>
          {clip.take_group_id && (
            <span className="px-1.5 py-0.5 rounded text-[10px] font-mono bg-violet-500/25 text-violet-200 border border-violet-500/40 backdrop-blur-sm flex items-center gap-0.5">
              <Layers className="w-2.5 h-2.5" />
              {clip.take_group_id}
            </span>
          )}
        </div>

        {/* Top-right: Quick Favorite / Reject */}
        <div className="absolute top-1.5 right-1.5 flex items-center gap-1 z-10">
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              onQuickPatch(clip.id, { is_favorite: !clip.is_favorite, ...(clip.is_favorite ? {} : { is_rejected: false }) })
            }}
            className={`p-1 rounded backdrop-blur-sm border transition-colors ${
              clip.is_favorite
                ? 'bg-amber-500/30 border-amber-400/60 text-amber-300'
                : 'bg-black/55 border-zinc-700/70 text-zinc-400 opacity-0 group-hover:opacity-100 hover:text-amber-300'
            }`}
            title="标记精选 (F)"
          >
            <Star className={`w-3.5 h-3.5 ${clip.is_favorite ? 'fill-amber-400' : ''}`} />
          </button>
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              onQuickPatch(clip.id, { is_rejected: !isRejected, tier: !isRejected ? 'REJECT' : 'B' })
            }}
            className={`p-1 rounded backdrop-blur-sm border transition-colors ${
              isRejected
                ? 'bg-rose-500/30 border-rose-400/60 text-rose-300'
                : 'bg-black/55 border-zinc-700/70 text-zinc-400 opacity-0 group-hover:opacity-100 hover:text-rose-300'
            }`}
            title="标记废片 (X)"
          >
            <Trash2 className="w-3.5 h-3.5" />
          </button>
        </div>

        {/* Bottom-right: Duration + Proxy Badge */}
        <div className="absolute bottom-1.5 right-1.5 flex items-center gap-1 pointer-events-none">
          {clip.proxy_status === 'DONE' && (
            <span className="px-1.5 py-0.5 rounded bg-emerald-600/85 text-white text-[10px] font-mono flex items-center gap-0.5">
              <Zap className="w-2.5 h-2.5" />
              PROXY
            </span>
          )}
          <span className="px-1.5 py-0.5 rounded bg-black/75 text-zinc-200 text-[10px] font-mono tabular-nums">
            {formatDuration(clip.duration)}
          </span>
        </div>

        {/* Mini QC Strip at very bottom of thumbnail */}
        {clip.qc_timeline && clip.qc_timeline.length > 0 && (
          <div className="absolute bottom-0 left-0 right-0 h-1 flex pointer-events-none">
            {clip.qc_timeline.slice(0, 60).map((pt, i) => (
              <div
                key={i}
                className={`flex-1 ${
                  pt.status === 'good' ? 'bg-emerald-500/80' : pt.status === 'warn' ? 'bg-amber-400/80' : 'bg-rose-500/90'
                }`}
              />
            ))}
          </div>
        )}
      </div>

      {/* Metadata Body */}
      <div className="p-2.5 flex flex-col gap-1.5 flex-1">
        <div className="flex items-start justify-between gap-2">
          <div
            onClick={() => onOpen(clip)}
            className="text-xs font-medium text-zinc-100 truncate cursor-pointer hover:text-amber-300"
            title={clip.file_path}
          >
            {clip.file_name}
          </div>
          {clip.overall_score !== null && (
            <span className="text-[11px] font-mono tabular-nums text-zinc-400 shrink-0">
              {Math.round(clip.overall_score)}分
            </span>
          )}
        </div>

        {/* Tech row: Log Profile + Res + FPS + 10-bit + Size */}
        <div className="flex flex-wrap items-center gap-1 text-[10px] font-mono text-zinc-400">
          <span className="px-1.5 py-0.5 rounded bg-amber-500/10 text-amber-300 border border-amber-500/20 truncate max-w-[115px]">
            {shortLog}
          </span>
          <span className="px-1 py-0.5 rounded bg-zinc-800/90 text-zinc-300">
            {resTag}·{Math.round(clip.fps_float)}p·{clip.bit_depth}b
          </span>
          <span className="text-zinc-500 ml-auto tabular-nums">{formatBytes(clip.file_size)}</span>
        </div>

        {/* QC Micro Scores */}
        {clip.sharpness_score !== null && (
          <div className="grid grid-cols-3 gap-1.5 text-[10px] font-mono text-zinc-400 pt-0.5">
            <div>
              <div className="flex justify-between">
                <span>清晰</span>
                <span className={clip.sharpness_score < 42 ? 'text-rose-400' : 'text-zinc-300'}>
                  {Math.round(clip.sharpness_score)}
                </span>
              </div>
              <div className="h-1 bg-zinc-800 rounded overflow-hidden mt-0.5">
                <div
                  className={`h-full ${clip.sharpness_score < 42 ? 'bg-rose-500' : 'bg-emerald-500'}`}
                  style={{ width: `${Math.min(100, clip.sharpness_score)}%` }}
                />
              </div>
            </div>
            <div>
              <div className="flex justify-between">
                <span>稳定</span>
                <span className={(clip.stability_score ?? 100) < 55 ? 'text-rose-400' : 'text-zinc-300'}>
                  {Math.round(clip.stability_score ?? 0)}
                </span>
              </div>
              <div className="h-1 bg-zinc-800 rounded overflow-hidden mt-0.5">
                <div
                  className={`h-full ${(clip.stability_score ?? 100) < 55 ? 'bg-rose-500' : 'bg-sky-500'}`}
                  style={{ width: `${Math.min(100, clip.stability_score ?? 0)}%` }}
                />
              </div>
            </div>
            <div>
              <div className="flex justify-between">
                <span>曝光</span>
                <span className={(clip.exposure_score ?? 100) < 55 ? 'text-amber-400' : 'text-zinc-300'}>
                  {Math.round(clip.exposure_score ?? 0)}
                </span>
              </div>
              <div className="h-1 bg-zinc-800 rounded overflow-hidden mt-0.5">
                <div
                  className={`h-full ${(clip.exposure_score ?? 100) < 55 ? 'bg-amber-500' : 'bg-violet-400'}`}
                  style={{ width: `${Math.min(100, clip.exposure_score ?? 0)}%` }}
                />
              </div>
            </div>
          </div>
        )}

        {/* Issues & AI Shot Tags */}
        <div className="flex flex-wrap items-center gap-1 pt-0.5">
          {(clip.clip_issues || []).map((iss) => (
            <span
              key={iss}
              className="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-300 border border-rose-500/30 text-[10px]"
            >
              {iss}
            </span>
          ))}
          {(clip.shot_tags || []).map((tg) => (
            <span
              key={tg}
              className="px-1.5 py-0.5 rounded bg-zinc-800/90 text-zinc-300 border border-zinc-700/60 text-[10px]"
            >
              {tg}
            </span>
          ))}
          {onFindSimilar && clip.embedded_at && (
            <button
              type="button"
              onClick={() => onFindSimilar(clip.id)}
              className="ml-auto text-[10px] text-sky-400 hover:text-sky-300 flex items-center gap-0.5 opacity-80 hover:opacity-100"
              title="找视觉相似镜头"
            >
              <Flame className="w-3 h-3" />
              找相似
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
