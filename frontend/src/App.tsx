import React, { useCallback, useEffect, useMemo, useState } from 'react'
import {
  CheckSquare,
  Cpu,
  Download,
  Film,
  FolderPlus,
  HardDrive,
  Loader2,
  Mic,
  Play,
  Plus,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Sparkles,
  Star,
  Trash2,
  Video,
  Zap,
} from 'lucide-react'
import type { ClipItem, JobInfo, LogProfileInfo, LutInfo, ProjectSummary, SystemInfo } from './types'
import { api, formatBytes, formatDuration } from './api'
import { ClipCard } from './components/ClipCard'
import { InspectorModal } from './components/InspectorModal'
import {
  PremiereExportPanel,
  ProxyFactoryPanel,
  SpeechEditorPanel,
  VisualSearchPanel,
} from './components/WorkspaceTabs'

type TabId = 'media' | 'vision' | 'speech' | 'proxy' | 'export'

export default function App() {
  const [sysInfo, setSysInfo] = useState<SystemInfo | null>(null)
  const [luts, setLuts] = useState<LutInfo[]>([])
  const [logProfiles, setLogProfiles] = useState<LogProfileInfo[]>([])
  const [projects, setProjects] = useState<ProjectSummary[]>([])
  const [activeProjectId, setActiveProjectId] = useState<string>('')
  const [clips, setClips] = useState<ClipItem[]>([])
  const [jobs, setJobs] = useState<JobInfo[]>([])
  const [activeTab, setActiveTab] = useState<TabId>('media')

  // Create project modal
  const [showNewModal, setShowNewModal] = useState(false)
  const [newProjName, setNewProjName] = useState('')
  const [newProjFolders, setNewProjFolders] = useState<string[]>([])
  const [folderInput, setFolderInput] = useState('')
  const [autoRunOnCreate, setAutoRunOnCreate] = useState(true)

  // Filters & selection
  const [tierFilter, setTierFilter] = useState<string>('ALL')
  const [logFilter, setLogFilter] = useState<string>('ALL')
  const [tagFilter, setTagFilter] = useState<string>('ALL')
  const [takeFilter, setTakeFilter] = useState<string>('ALL')
  const [favOnly, setFavOnly] = useState(false)
  const [hideRejected, setHideRejected] = useState(false)
  const [sortBy, setSortBy] = useState<'time' | 'score' | 'size' | 'duration'>('time')
  const [searchQ, setSearchQ] = useState('')
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())

  // Inspector & similar shot shortcut
  const [inspector, setInspector] = useState<{ clipId: string; seekSec?: number } | null>(null)
  const [similarSourceId, setSimilarSourceId] = useState<string | null>(null)
  const [showHotkeys, setShowHotkeys] = useState(false)
  const [batchLut, setBatchLut] = useState('')
  const [toast, setToast] = useState<string>('')

  const notify = (msg: string) => {
    setToast(msg)
    setTimeout(() => setToast((cur) => (cur === msg ? '' : cur)), 4500)
  }

  const reloadLuts = useCallback(async () => {
    const res = await api.listLuts()
    setLuts(res.luts)
    setLogProfiles(res.log_profiles)
  }, [])

  const reloadProjects = useCallback(async () => {
    const list = await api.listProjects()
    setProjects(list)
    if (!activeProjectId && list.length > 0) {
      setActiveProjectId(list[0].id)
    }
  }, [activeProjectId])

  const reloadActiveProjectData = useCallback(async (pid: string) => {
    if (!pid) return
    const [clipList, jobList] = await Promise.all([api.listClips(pid), api.listJobs(pid)])
    setClips(clipList)
    setJobs(jobList)
  }, [])

  useEffect(() => {
    api.systemInfo().then(setSysInfo).catch(() => {})
    reloadLuts().catch(() => {})
    reloadProjects().catch(() => {})
  }, [])

  useEffect(() => {
    if (activeProjectId) {
      setSelectedIds(new Set())
      reloadActiveProjectData(activeProjectId).catch(() => {})
    } else {
      setClips([])
      setJobs([])
    }
  }, [activeProjectId, reloadActiveProjectData])

  // Poll running jobs automatically every 1.2s and refresh clips when done
  const runningJobs = useMemo(() => jobs.filter((j) => j.status === 'running' || j.status === 'queued'), [jobs])
  useEffect(() => {
    if (!activeProjectId || runningJobs.length === 0) return
    const timer = setInterval(async () => {
      try {
        const freshJobs = await api.listJobs(activeProjectId)
        setJobs(freshJobs)
        const stillRunning = freshJobs.some((j) => j.status === 'running' || j.status === 'queued')
        // Periodically refresh clips so thumbnails/scores pop in live!
        const freshClips = await api.listClips(activeProjectId)
        setClips(freshClips)
        if (!stillRunning) {
          reloadProjects()
        }
      } catch {
        // ignore transient poll error
      }
    }, 1500)
    return () => clearInterval(timer)
  }, [activeProjectId, runningJobs.length, reloadProjects])

  const activeProject = useMemo(
    () => projects.find((p) => p.id === activeProjectId) || null,
    [projects, activeProjectId]
  )

  const uniqueLogs = useMemo(() => Array.from(new Set(clips.map((c) => c.log_profile).filter(Boolean))), [clips])
  const uniqueTags = useMemo(() => Array.from(new Set(clips.flatMap((c) => c.shot_tags || []))), [clips])
  const uniqueTakes = useMemo(() => Array.from(new Set(clips.map((c) => c.take_group_id).filter(Boolean))).sort(), [clips])

  const filteredClips = useMemo(() => {
    const q = searchQ.trim().toLowerCase()
    const list = clips.filter((c) => {
      const isRej = c.is_rejected || c.tier === 'REJECT'
      if (tierFilter !== 'ALL') {
        if (tierFilter === 'REJECT' && !isRej) return false
        if (tierFilter !== 'REJECT' && c.tier !== tierFilter) return false
      }
      if (logFilter !== 'ALL' && c.log_profile !== logFilter) return false
      if (tagFilter !== 'ALL' && !(c.shot_tags || []).includes(tagFilter)) return false
      if (takeFilter !== 'ALL' && c.take_group_id !== takeFilter) return false
      if (favOnly && !c.is_favorite) return false
      if (hideRejected && isRej) return false
      if (q) {
        const hay = `${c.file_name} ${c.folder_group} ${c.camera_model} ${c.log_profile} ${c.notes} ${(c.shot_tags || []).join(' ')} ${(c.clip_issues || []).join(' ')}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
    return list.sort((a, b) => {
      if (sortBy === 'score') return (b.overall_score || 0) - (a.overall_score || 0)
      if (sortBy === 'size') return (b.file_size || 0) - (a.file_size || 0)
      if (sortBy === 'duration') return (b.duration || 0) - (a.duration || 0)
      return (a.creation_time || a.file_name).localeCompare(b.creation_time || b.file_name)
    })
  }, [clips, tierFilter, logFilter, tagFilter, takeFilter, favOnly, hideRejected, searchQ, sortBy])

  const stats = useMemo(() => {
    const totalBytes = clips.reduce((s, c) => s + (c.file_size || 0), 0)
    const totalDur = clips.reduce((s, c) => s + (c.duration || 0), 0)
    const tierA = clips.filter((c) => c.tier === 'A' || c.is_favorite).length
    const rejects = clips.filter((c) => c.is_rejected || c.tier === 'REJECT').length
    const proxies = clips.filter((c) => c.proxy_status === 'DONE').length
    const logMap = new Map<string, { count: number; bytes: number }>()
    for (const c of clips) {
      const k = c.log_profile || '未知'
      const cur = logMap.get(k) || { count: 0, bytes: 0 }
      cur.count += 1
      cur.bytes += c.file_size || 0
      logMap.set(k, cur)
    }
    const logBreakdown = Array.from(logMap.entries()).sort((a, b) => b[1].bytes - a[1].bytes)
    return { totalBytes, totalDur, tierA, rejects, proxies, logBreakdown }
  }, [clips])

  const handleCreateProject = async () => {
    const folders = [...newProjFolders]
    if (folderInput.trim()) folders.push(folderInput.trim())
    if (!newProjName.trim() || folders.length === 0) {
      notify('请填写项目名并至少添加一个素材文件夹')
      return
    }
    const proj = await api.createProject(newProjName.trim(), folders)
    setShowNewModal(false)
    setNewProjName('')
    setNewProjFolders([])
    setFolderInput('')
    await reloadProjects()
    setActiveProjectId(proj.id)
    if (autoRunOnCreate) {
      const job = await api.runPipeline(proj.id, {
        run_vision: true,
        run_transcribe: false,
        whisper_model: 'small',
        language: 'zh',
      })
      setJobs((prev) => [job, ...prev])
      notify('项目已创建，正在后台自动扫描、体检灰片并建立 GPU 视觉索引...')
    }
  }

  const handleQuickPatch = async (clipId: string, patch: Record<string, any>) => {
    const updated = await api.patchClip(clipId, patch)
    setClips((prev) => prev.map((c) => (c.id === clipId ? { ...c, ...updated } : c)))
  }

  const handleBatchAction = async (payload: Record<string, any>, label: string) => {
    if (!activeProjectId || selectedIds.size === 0) return
    const res = await api.batchPatchClips(activeProjectId, {
      clip_ids: Array.from(selectedIds),
      ...payload,
    })
    if (res.job) setJobs((prev) => [res.job!, ...prev])
    await reloadActiveProjectData(activeProjectId)
    notify(`已对 ${res.updated} 条素材执行：${label}`)
  }

  const triggerJob = async (fn: () => Promise<JobInfo>, msg: string) => {
    try {
      const j = await fn()
      setJobs((prev) => [j, ...prev])
      notify(msg)
    } catch (e: any) {
      notify(`启动失败: ${e.message}`)
    }
  }

  const openInspector = (clip: ClipItem, seekSec?: number) => {
    setInspector({ clipId: clip.id, seekSec })
  }

  const navigateInspector = (delta: number) => {
    if (!inspector || filteredClips.length === 0) return
    const idx = filteredClips.findIndex((c) => c.id === inspector.clipId)
    if (idx < 0) return
    const nextIdx = (idx + delta + filteredClips.length) % filteredClips.length
    setInspector({ clipId: filteredClips[nextIdx].id })
  }

  return (
    <div className="min-h-screen flex flex-col bg-[#0b0d10] text-zinc-100">
      {/* Top Studio Header */}
      <header className="h-14 px-4 border-b border-zinc-800/90 bg-[#0e1116] flex items-center justify-between gap-4 sticky top-0 z-30">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-lg bg-gradient-to-br from-amber-400 to-orange-600 flex items-center justify-center text-zinc-950 font-black text-sm shadow">
            LC
          </div>
          <div>
            <div className="text-sm font-bold tracking-tight text-zinc-100 leading-none">
              LogCut Studio <span className="text-[11px] font-normal text-amber-400 ml-1">灰片快剪工作台</span>
            </div>
            <div className="text-[10px] font-mono text-zinc-500 mt-0.5">
              专为 Premiere Pro 灰片大工程定制 · 绿色便携免安装
            </div>
          </div>
        </div>

        {/* Project Switcher */}
        <div className="flex items-center gap-2">
          <select
            value={activeProjectId}
            onChange={(e) => setActiveProjectId(e.target.value)}
            className="bg-zinc-950 border border-zinc-700 rounded-lg px-3 py-1.5 text-xs text-zinc-100 min-w-[200px]"
          >
            {projects.length === 0 && <option value="">尚未创建素材项目</option>}
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name} ({p.clip_count || 0}条 · {formatBytes(p.total_size || 0)})
              </option>
            ))}
          </select>
          <button
            onClick={() => setShowNewModal(true)}
            className="px-3 py-1.5 rounded-lg bg-amber-500 hover:bg-amber-400 text-zinc-950 font-semibold text-xs flex items-center gap-1"
          >
            <Plus className="w-3.5 h-3.5" />
            新建/导入素材盘
          </button>
          {activeProject && (
            <button
              onClick={async () => {
                if (!confirm(`确定删除项目「${activeProject.name}」的索引记录吗？（绝不会删除硬盘原片）`)) return
                await api.deleteProject(activeProject.id)
                setActiveProjectId('')
                await reloadProjects()
              }}
              className="p-1.5 rounded-lg bg-zinc-900 hover:bg-rose-900/50 border border-zinc-800 text-zinc-400 hover:text-rose-300"
              title="删除当前项目索引（不删原片）"
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
          )}
        </div>

        {/* Hardware Telemetry Pill + Free VRAM */}
        <div className="hidden md:flex items-center gap-2 text-[11px] font-mono">
          <button
            onClick={() => setShowHotkeys(true)}
            className="px-2.5 py-1 rounded-full bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-zinc-300"
            title="查看看片快捷键"
          >
            ? 快捷键
          </button>
          {sysInfo?.cuda_available ? (
            <>
              <span className="px-2.5 py-1 rounded-full bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 flex items-center gap-1.5">
                <Cpu className="w-3.5 h-3.5" />
                {sysInfo.gpu_name.replace('NVIDIA GeForce ', '')}
                {sysInfo.vram_total_gb > 0 ? ` · ${sysInfo.vram_total_gb}G` : ''}
                {sysInfo.low_vram_mode ? ' (省显存)' : ''}
              </span>
              <button
                onClick={async () => {
                  const res = await api.freeVram()
                  const fresh = await api.systemInfo()
                  setSysInfo(fresh)
                  notify(`显存已清理，当前可用约 ${res.vram_free_gb} GB / ${res.vram_total_gb} GB`)
                }}
                className="px-2.5 py-1 rounded-full bg-zinc-900 hover:bg-amber-500/20 border border-zinc-700 hover:border-amber-500/50 text-zinc-300 hover:text-amber-200"
                title="卸载缓存的 AI 模型释放显存给 Premiere Pro"
              >
                释放显存
              </button>
            </>
          ) : (
            <span className="px-2.5 py-1 rounded-full bg-zinc-800 text-zinc-400">CPU 模式</span>
          )}
          {sysInfo && (
            <span className="hidden xl:flex px-2.5 py-1 rounded-full bg-zinc-900 border border-zinc-800 text-zinc-400 items-center gap-1">
              <HardDrive className="w-3 h-3" />
              磁盘可用 {sysInfo.disk_free_gb} GB
            </span>
          )}
        </div>
      </header>

      {/* Active Job Progress Strip */}
      {runningJobs.length > 0 && (
        <div className="bg-amber-500/10 border-b border-amber-500/30 px-4 py-2 flex items-center gap-3">
          <Loader2 className="w-4 h-4 text-amber-400 animate-spin shrink-0" />
          <div className="flex-1 min-w-0">
            <div className="flex items-center justify-between text-xs mb-1">
              <span className="text-amber-200 font-medium truncate">{runningJobs[0].message}</span>
              <span className="font-mono text-amber-300 ml-2 shrink-0">{Math.round(runningJobs[0].progress)}%</span>
            </div>
            <div className="h-1.5 bg-zinc-900 rounded-full overflow-hidden">
              <div
                className="h-full bg-amber-400 transition-all duration-300"
                style={{ width: `${Math.max(3, runningJobs[0].progress)}%` }}
              />
            </div>
          </div>
        </div>
      )}

      {/* Main Content */}
      {!activeProject ? (
        <div className="flex-1 flex items-center justify-center p-6">
          <div className="max-w-xl w-full bg-[#12151b] border border-zinc-800 rounded-2xl p-8 text-center flex flex-col items-center gap-4">
            <div className="w-14 h-14 rounded-2xl bg-amber-500/15 border border-amber-500/30 flex items-center justify-center text-amber-400">
              <Film className="w-7 h-7" />
            </div>
            <h1 className="text-xl font-bold text-zinc-100">把几百 G 灰片素材的脏活累活，交给本地 GPU</h1>
            <p className="text-xs text-zinc-400 leading-relaxed max-w-md">
              导入相机卡或素材盘后，自动识别 Sony S-Log3 / Canon C-Log / V-Log / D-Log M / Apple Log 并挂 Rec.709 还原预览、自动标出失焦/抖动/过曝废片、支持中文搜画面 & 搜台词、NVENC 极速生成带还原 LUT 的代理，一键导出 Premiere Pro 无损三轨筛选时间线。
            </p>
            <button
              onClick={() => setShowNewModal(true)}
              className="mt-2 px-6 py-2.5 rounded-xl bg-amber-500 hover:bg-amber-400 text-zinc-950 font-bold text-sm flex items-center gap-2"
            >
              <FolderPlus className="w-4 h-4" />
              新建项目并选择素材文件夹
            </button>
          </div>
        </div>
      ) : (
        <div className="flex-1 flex flex-col max-w-[1800px] w-full mx-auto px-4 py-4 gap-4">
          {/* Project Action Bar + Stats */}
          <div className="bg-[#12151b] border border-zinc-800 rounded-xl p-3.5 flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-4 text-xs">
              <div>
                <span className="text-zinc-500">总素材 </span>
                <span className="font-mono font-bold text-zinc-100">{clips.length} 条</span>
              </div>
              <div>
                <span className="text-zinc-500">总大小 </span>
                <span className="font-mono font-bold text-zinc-100">{formatBytes(stats.totalBytes)}</span>
              </div>
              <div>
                <span className="text-zinc-500">总时长 </span>
                <span className="font-mono font-bold text-zinc-100">{formatDuration(stats.totalDur)}</span>
              </div>
              <div>
                <span className="text-zinc-500">A级/收藏 </span>
                <span className="font-mono font-bold text-emerald-400">{stats.tierA}</span>
              </div>
              <div>
                <span className="text-zinc-500">废片 </span>
                <span className="font-mono font-bold text-rose-400">{stats.rejects}</span>
              </div>
              <div>
                <span className="text-zinc-500">代理 </span>
                <span className="font-mono font-bold text-sky-400">{stats.proxies}</span>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                onClick={() =>
                  triggerJob(
                    () =>
                      api.runPipeline(activeProject.id, {
                        run_vision: true,
                        run_transcribe: false,
                        whisper_model: 'small',
                        language: 'zh',
                      }),
                    '已启动一键全自动处理（扫描 → 灰片体检与雪碧图 → GPU 视觉索引）'
                  )
                }
                className="px-3.5 py-1.5 rounded-lg bg-amber-500 hover:bg-amber-400 text-zinc-950 font-semibold text-xs flex items-center gap-1.5"
              >
                <Play className="w-3.5 h-3.5" />
                一键全自动体检 + 建索引
              </button>
              <button
                onClick={() => triggerJob(() => api.scanProject(activeProject.id), '正在重新扫描目录新素材...')}
                className="px-2.5 py-1.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-xs text-zinc-200 flex items-center gap-1"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                扫新素材
              </button>
              <button
                onClick={() => triggerJob(() => api.analyzeProject(activeProject.id, false), '正在执行灰片体检...')}
                className="px-2.5 py-1.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-xs text-zinc-200"
              >
                仅体检未检素材
              </button>
            </div>
          </div>

          {/* 5 Workspace Tabs */}
          <nav className="flex items-center gap-1.5 border-b border-zinc-800 pb-2 overflow-x-auto">
            {[
              { id: 'media', label: '1. 灰片筛片台', icon: Film, badge: clips.length },
              { id: 'vision', label: '2. AI 搜画面 & 多条对比', icon: Sparkles, badge: uniqueTakes.length || undefined },
              { id: 'speech', label: '3. 语音搜台词 & 去气口', icon: Mic },
              { id: 'proxy', label: '4. GPU 硬件代理工厂', icon: Zap, badge: stats.proxies || undefined },
              { id: 'export', label: '5. Premiere Pro 导出', icon: Video },
            ].map((t) => {
              const Icon = t.icon
              const active = activeTab === t.id
              return (
                <button
                  key={t.id}
                  onClick={() => setActiveTab(t.id as TabId)}
                  className={`px-3.5 py-2 rounded-lg text-xs font-medium flex items-center gap-1.5 shrink-0 transition-colors ${
                    active
                      ? 'bg-amber-500/15 text-amber-300 border border-amber-500/40'
                      : 'text-zinc-400 hover:text-zinc-100 hover:bg-zinc-900 border border-transparent'
                  }`}
                >
                  <Icon className="w-3.5 h-3.5" />
                  {t.label}
                  {t.badge !== undefined && (
                    <span className="px-1.5 py-0.2 rounded-full bg-zinc-800 text-[10px] font-mono text-zinc-300">
                      {t.badge}
                    </span>
                  )}
                </button>
              )
            })}
          </nav>

          {/* TAB 1: MEDIA & LOG TRIAGE */}
          {activeTab === 'media' && (
            <div className="flex flex-col gap-3">
              {/* Clickable Log / Camera Profile Breakdown Strip */}
              {stats.logBreakdown.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-mono">
                  <span className="text-zinc-500 mr-1">灰片分布:</span>
                  {stats.logBreakdown.map(([lp, info]) => {
                    const active = logFilter === lp
                    return (
                      <button
                        key={lp}
                        onClick={() => setLogFilter(active ? 'ALL' : lp)}
                        className={`px-2.5 py-1 rounded-full border transition-colors ${
                          active
                            ? 'bg-amber-500/20 border-amber-500 text-amber-200'
                            : 'bg-zinc-900/90 border-zinc-800 text-zinc-300 hover:border-zinc-600'
                        }`}
                      >
                        {lp.split('/')[0].replace(' (标准色彩)', '').trim()} · {info.count}条 · {formatBytes(info.bytes)}
                      </button>
                    )
                  })}
                </div>
              )}

              {/* Filter & Sort Toolbar */}
              <div className="bg-[#12151b] border border-zinc-800 rounded-xl p-3 flex flex-wrap items-center gap-2">
                <div className="relative min-w-[200px] flex-1 max-w-xs">
                  <Search className="w-3.5 h-3.5 text-zinc-500 absolute left-2.5 top-1/2 -translate-y-1/2" />
                  <input
                    value={searchQ}
                    onChange={(e) => setSearchQ(e.target.value)}
                    placeholder="过滤文件名 / 机位 / 标签 / 备注..."
                    className="w-full bg-zinc-950 border border-zinc-700 rounded-lg pl-8 pr-2.5 py-1.5 text-xs text-zinc-100 outline-none focus:border-amber-500"
                  />
                </div>

                {/* Tier pills */}
                <div className="flex items-center gap-1 bg-zinc-950 p-1 rounded-lg border border-zinc-800">
                  {[
                    { k: 'ALL', l: '全部' },
                    { k: 'A', l: 'A级' },
                    { k: 'B', l: 'B级' },
                    { k: 'C', l: 'C级' },
                    { k: 'REJECT', l: '废片' },
                  ].map((it) => (
                    <button
                      key={it.k}
                      onClick={() => setTierFilter(it.k)}
                      className={`px-2 py-1 rounded text-[11px] font-medium ${
                        tierFilter === it.k ? 'bg-amber-500 text-zinc-950 font-semibold' : 'text-zinc-400 hover:text-zinc-200'
                      }`}
                    >
                      {it.l}
                    </button>
                  ))}
                </div>

                {uniqueLogs.length > 0 && (
                  <select
                    value={logFilter}
                    onChange={(e) => setLogFilter(e.target.value)}
                    className="bg-zinc-950 border border-zinc-700 rounded-lg px-2 py-1.5 text-xs text-zinc-200"
                  >
                    <option value="ALL">全部灰片格式</option>
                    {uniqueLogs.map((lg) => (
                      <option key={lg} value={lg}>
                        {lg}
                      </option>
                    ))}
                  </select>
                )}

                {uniqueTags.length > 0 && (
                  <select
                    value={tagFilter}
                    onChange={(e) => setTagFilter(e.target.value)}
                    className="bg-zinc-950 border border-zinc-700 rounded-lg px-2 py-1.5 text-xs text-zinc-200"
                  >
                    <option value="ALL">全部 AI 景别标签</option>
                    {uniqueTags.map((tg) => (
                      <option key={tg} value={tg}>
                        {tg}
                      </option>
                    ))}
                  </select>
                )}

                {uniqueTakes.length > 0 && (
                  <select
                    value={takeFilter}
                    onChange={(e) => setTakeFilter(e.target.value)}
                    className="bg-zinc-950 border border-zinc-700 rounded-lg px-2 py-1.5 text-xs text-zinc-200"
                  >
                    <option value="ALL">全部 Take 组</option>
                    {uniqueTakes.map((tk) => (
                      <option key={tk} value={tk}>
                        {tk}
                      </option>
                    ))}
                  </select>
                )}

                <button
                  onClick={() => setFavOnly((v) => !v)}
                  className={`px-2.5 py-1.5 rounded-lg text-xs border flex items-center gap-1 ${
                    favOnly
                      ? 'bg-amber-500/20 border-amber-500/50 text-amber-300'
                      : 'bg-zinc-950 border-zinc-800 text-zinc-400'
                  }`}
                >
                  <Star className="w-3 h-3" />
                  仅收藏
                </button>
                <button
                  onClick={() => setHideRejected((v) => !v)}
                  className={`px-2.5 py-1.5 rounded-lg text-xs border ${
                    hideRejected
                      ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                      : 'bg-zinc-950 border-zinc-800 text-zinc-400'
                  }`}
                >
                  隐藏废片
                </button>

                <div className="flex items-center gap-1 ml-auto">
                  <SlidersHorizontal className="w-3.5 h-3.5 text-zinc-500" />
                  <select
                    value={sortBy}
                    onChange={(e) => setSortBy(e.target.value as any)}
                    className="bg-zinc-950 border border-zinc-700 rounded-lg px-2 py-1.5 text-xs text-zinc-200"
                  >
                    <option value="time">按拍摄时间/名称</option>
                    <option value="score">按体检评分高→低</option>
                    <option value="duration">按时长高→低</option>
                    <option value="size">按文件体积高→低</option>
                  </select>
                </div>
              </div>

              {/* Multi-Select Batch Action Bar */}
              {selectedIds.size > 0 && (
                <div className="bg-amber-500/10 border border-amber-500/40 rounded-xl px-3.5 py-2 flex flex-wrap items-center gap-2 text-xs">
                  <span className="font-semibold text-amber-300 flex items-center gap-1">
                    <CheckSquare className="w-4 h-4" />
                    已勾选 {selectedIds.size} 条
                  </span>
                  <button
                    onClick={() => setSelectedIds(new Set(filteredClips.map((c) => c.id)))}
                    className="px-2 py-1 rounded bg-zinc-900 hover:bg-zinc-800 text-zinc-300"
                  >
                    全选当前 ({filteredClips.length})
                  </button>
                  <button
                    onClick={() => setSelectedIds(new Set())}
                    className="px-2 py-1 rounded bg-zinc-900 hover:bg-zinc-800 text-zinc-400"
                  >
                    取消全选
                  </button>
                  <div className="h-4 w-px bg-zinc-700 mx-1" />
                  <button
                    onClick={() => handleBatchAction({ tier: 'A', is_favorite: true, is_rejected: false }, '批量设为 A 级精选')}
                    className="px-2.5 py-1 rounded bg-emerald-600/25 border border-emerald-500/40 text-emerald-300"
                  >
                    批量标 A 精选
                  </button>
                  <button
                    onClick={() => handleBatchAction({ tier: 'REJECT', is_rejected: true }, '批量标为废片')}
                    className="px-2.5 py-1 rounded bg-rose-600/25 border border-rose-500/40 text-rose-300"
                  >
                    批量标废片
                  </button>
                  <select
                    value={batchLut}
                    onChange={(e) => setBatchLut(e.target.value)}
                    className="bg-zinc-950 border border-zinc-700 rounded px-2 py-1 text-xs text-zinc-200 max-w-[200px]"
                  >
                    <option value="">批量更换还原 LUT...</option>
                    {luts.map((l) => (
                      <option key={l.filename} value={l.filename}>
                        {l.title}
                      </option>
                    ))}
                  </select>
                  {batchLut && (
                    <button
                      onClick={() =>
                        handleBatchAction(
                          { assigned_lut: batchLut, refresh_previews: true },
                          `批量应用 LUT (${batchLut}) 并重绘预览`
                        )
                      }
                      className="px-2.5 py-1 rounded bg-amber-500 text-zinc-950 font-semibold"
                    >
                      应用 LUT 并重绘预览
                    </button>
                  )}
                </div>
              )}

              {/* Clip Grid */}
              {filteredClips.length === 0 ? (
                <div className="py-16 text-center text-xs text-zinc-500 border border-dashed border-zinc-800 rounded-xl">
                  {clips.length === 0
                    ? '当前项目尚无素材，点击上方“一键全自动体检 + 建索引”开始扫描素材文件夹。'
                    : '当前筛选条件下没有匹配素材。'}
                </div>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-3">
                  {filteredClips.map((c) => (
                    <ClipCard
                      key={c.id}
                      clip={c}
                      selected={selectedIds.has(c.id)}
                      onToggleSelect={(cid) => {
                        setSelectedIds((prev) => {
                          const next = new Set(prev)
                          if (next.has(cid)) next.delete(cid)
                          else next.add(cid)
                          return next
                        })
                      }}
                      onOpen={openInspector}
                      onQuickPatch={handleQuickPatch}
                      onFindSimilar={(cid) => {
                        setSimilarSourceId(cid)
                        setActiveTab('vision')
                      }}
                    />
                  ))}
                </div>
              )}
            </div>
          )}

          {/* TAB 2: AI VISUAL SEARCH & MULTI-TAKE */}
          {activeTab === 'vision' && (
            <VisualSearchPanel
              projectId={activeProject.id}
              clips={clips}
              similarSourceId={similarSourceId}
              onClearSimilar={() => setSimilarSourceId(null)}
              onOpenClip={openInspector}
              onQuickPatch={handleQuickPatch}
              onStartVisionIndex={(force) =>
                triggerJob(() => api.indexVision(activeProject.id, force), '已启动本地 GPU SigLIP 2 中文视觉索引...')
              }
            />
          )}

          {/* TAB 3: SPEECH & AUTO-SILENCE CUTTER */}
          {activeTab === 'speech' && (
            <SpeechEditorPanel
              projectId={activeProject.id}
              clips={clips}
              onOpenClip={openInspector}
              onStartTranscribe={(model_size, language) =>
                triggerJob(
                  () => api.transcribeProject(activeProject.id, { model_size, language }),
                  `已启动 Faster-Whisper (${model_size}) 批量语音转文字...`
                )
              }
              onExportSpeechXml={() => setActiveTab('export')}
            />
          )}

          {/* TAB 4: RTX 5080 PROXY FACTORY */}
          {activeTab === 'proxy' && (
            <ProxyFactoryPanel
              projectId={activeProject.id}
              clips={clips}
              selectedIds={selectedIds}
              systemInfo={sysInfo}
              onJobStarted={(job) => {
                setJobs((prev) => [job, ...prev])
                notify('NVENC 硬件代理任务已启动！')
              }}
            />
          )}

          {/* TAB 5: PREMIERE PRO EXPORT */}
          {activeTab === 'export' && (
            <PremiereExportPanel
              projectId={activeProject.id}
              clips={clips}
              selectedIds={selectedIds}
              systemInfo={sysInfo}
            />
          )}
        </div>
      )}

      {/* Inspector Modal */}
      {inspector && (
        <InspectorModal
          clipId={inspector.clipId}
          initialSeek={inspector.seekSec}
          luts={luts}
          logProfiles={logProfiles}
          onClose={() => setInspector(null)}
          onPrev={() => navigateInspector(-1)}
          onNext={() => navigateInspector(1)}
          onClipUpdated={(updated) => setClips((prev) => prev.map((c) => (c.id === updated.id ? { ...c, ...updated } : c)))}
          onLutsReload={reloadLuts}
          onFindSimilar={(cid) => {
            setSimilarSourceId(cid)
            setActiveTab('vision')
          }}
        />
      )}

      {/* New Project Modal */}
      {showNewModal && (
        <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-[#12151b] border border-zinc-700 rounded-2xl max-w-lg w-full p-5 flex flex-col gap-4 shadow-2xl">
            <h2 className="text-base font-bold text-zinc-100">新建剪辑项目 / 导入素材盘</h2>
            <div className="flex flex-col gap-1.5">
              <label className="text-xs text-zinc-400">项目名称</label>
              <input
                value={newProjName}
                onChange={(e) => setNewProjName(e.target.value)}
                placeholder="例如：2026_品牌宣传片_A+B机位"
                className="bg-zinc-950 border border-zinc-700 rounded-lg px-3 py-2 text-sm text-zinc-100 outline-none focus:border-amber-500"
              />
            </div>

            <div className="flex flex-col gap-1.5">
              <label className="text-xs text-zinc-400">素材文件夹（支持同时添加多张相机卡 / 多块硬盘目录）</label>
              <div className="flex gap-2">
                <input
                  value={folderInput}
                  onChange={(e) => setFolderInput(e.target.value)}
                  placeholder="直接粘贴路径如 E:\拍摄素材\A卡 或点击右侧选择..."
                  className="flex-1 bg-zinc-950 border border-zinc-700 rounded-lg px-3 py-2 text-xs font-mono text-zinc-100"
                />
                <button
                  onClick={async () => {
                    const res = await api.browseFolder()
                    if (!res.cancelled && res.path) {
                      setNewProjFolders((prev) => (prev.includes(res.path) ? prev : [...prev, res.path]))
                    }
                  }}
                  className="px-3 py-2 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-xs text-zinc-100 shrink-0"
                >
                  浏览文件夹
                </button>
                <button
                  onClick={() => {
                    if (folderInput.trim()) {
                      setNewProjFolders((prev) => [...prev, folderInput.trim()])
                      setFolderInput('')
                    }
                  }}
                  className="px-3 py-2 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-xs text-amber-300 shrink-0"
                >
                  添加
                </button>
              </div>
              {newProjFolders.length > 0 && (
                <div className="flex flex-col gap-1 mt-1">
                  {newProjFolders.map((f, idx) => (
                    <div
                      key={idx}
                      className="flex items-center justify-between px-2.5 py-1.5 rounded bg-zinc-950 border border-zinc-800 text-xs font-mono text-zinc-300"
                    >
                      <span className="truncate">{f}</span>
                      <button
                        onClick={() => setNewProjFolders((prev) => prev.filter((_, i) => i !== idx))}
                        className="text-zinc-500 hover:text-rose-400 ml-2"
                      >
                        ✕
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <label className="flex items-center gap-2 text-xs text-zinc-300 cursor-pointer">
              <input
                type="checkbox"
                checked={autoRunOnCreate}
                onChange={(e) => setAutoRunOnCreate(e.target.checked)}
                className="accent-amber-500"
              />
              创建后立即执行「一键全自动处理」（扫描 + 灰片还原体检 + GPU 视觉索引）
            </label>

            <div className="flex justify-end gap-2 pt-2 border-t border-zinc-800">
              <button
                onClick={() => setShowNewModal(false)}
                className="px-4 py-2 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-xs text-zinc-300"
              >
                取消
              </button>
              <button
                onClick={handleCreateProject}
                className="px-5 py-2 rounded-lg bg-amber-500 hover:bg-amber-400 text-zinc-950 font-semibold text-xs"
              >
                创建并导入
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Hotkeys Cheatsheet Modal */}
      {showHotkeys && (
        <div
          className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => setShowHotkeys(false)}
        >
          <div
            className="bg-[#12151b] border border-zinc-700 rounded-2xl max-w-md w-full p-5 flex flex-col gap-3 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-zinc-100">监视器看片快捷键（对齐 PR / 达芬奇习惯）</h3>
              <button onClick={() => setShowHotkeys(false)} className="text-zinc-400 hover:text-zinc-200 text-xs">
                关闭
              </button>
            </div>
            <div className="grid grid-cols-2 gap-2 text-xs">
              {[
                ['Space', '播放 / 暂停'],
                ['J / K / L', '倒退 / 停 / 变速快进'],
                ['← / →', '快退/快进 1 秒（Shift 为 0.1 秒）'],
                ['I / O', '设入点 / 设出点'],
                ['Enter', '将当前入出点存为精选段'],
                ['W', '原灰片 ⇄ Rec.709 分屏滑块对比'],
                ['C', 'IRE 伪彩曝光监视器开关'],
                ['1 / 2 / 3', '定级 A / B / C'],
                ['F / X', '标记收藏精选 / 标记废片'],
                ['[ / ]', '切换上一条 / 下一条素材'],
              ].map(([k, d]) => (
                <div key={k} className="flex items-center justify-between bg-zinc-950 border border-zinc-800 rounded-lg px-2.5 py-1.5">
                  <kbd className="font-mono text-amber-300 font-semibold">{k}</kbd>
                  <span className="text-zinc-400 text-[11px]">{d}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* Toast Notification */}
      {toast && (
        <div className="fixed bottom-5 right-5 z-50 px-4 py-2.5 rounded-xl bg-zinc-900 border border-amber-500/50 text-amber-200 text-xs shadow-2xl">
          {toast}
        </div>
      )}
    </div>
  )
}
