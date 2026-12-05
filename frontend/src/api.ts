import type {
  AutoCutResult,
  ClipItem,
  JobInfo,
  LogProfileInfo,
  LutInfo,
  PremiereExportResult,
  ProjectSummary,
  SystemInfo,
  TranscriptItem,
  VisualSearchHit,
} from './types'

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  })
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      const body = await res.json()
      msg = body.detail || body.message || msg
    } catch {
      // ignore
    }
    throw new Error(msg)
  }
  return res.json()
}

export const api = {
  systemInfo: () => req<SystemInfo>('/api/system/info'),
  freeVram: () =>
    req<{ ok: boolean; unloaded_vision: boolean; unloaded_whisper: boolean; vram_total_gb: number; vram_free_gb: number }>(
      '/api/system/free-vram',
      { method: 'POST' }
    ),
  browseFolder: () => req<{ path: string; cancelled: boolean }>('/api/system/browse-folder', { method: 'POST' }),
  openPath: (path: string) => req<{ ok: boolean }>('/api/system/open-path', { method: 'POST', body: JSON.stringify({ path }) }),

  listLuts: () => req<{ luts: LutInfo[]; log_profiles: LogProfileInfo[] }>('/api/luts'),
  getLutWebGL: (filename: string) =>
    req<{ filename: string; size: number; width: number; height: number; rgba_base64: string }>(
      `/api/luts/${encodeURIComponent(filename)}/webgl`
    ),
  uploadLut: async (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    const res = await fetch('/api/luts/upload', { method: 'POST', body: fd })
    if (!res.ok) {
      const err = await res.json().catch(() => ({}))
      throw new Error(err.detail || '上传 LUT 失败')
    }
    return res.json()
  },

  listProjects: () => req<ProjectSummary[]>('/api/projects'),
  createProject: (name: string, root_folders: string[]) =>
    req<ProjectSummary>('/api/projects', { method: 'POST', body: JSON.stringify({ name, root_folders }) }),
  getProject: (id: string) => req<ProjectSummary>(`/api/projects/${id}`),
  updateProjectFolders: (id: string, root_folders: string[]) =>
    req<ProjectSummary>(`/api/projects/${id}/folders`, { method: 'PUT', body: JSON.stringify({ root_folders }) }),
  deleteProject: (id: string) => req<{ ok: boolean }>(`/api/projects/${id}`, { method: 'DELETE' }),

  scanProject: (id: string) => req<JobInfo>(`/api/projects/${id}/scan`, { method: 'POST' }),
  analyzeProject: (id: string, force = false, clip_ids?: string[]) =>
    req<JobInfo>(`/api/projects/${id}/analyze`, { method: 'POST', body: JSON.stringify({ force, clip_ids, workers: 3 }) }),
  indexVision: (id: string, force = false) =>
    req<JobInfo>(`/api/projects/${id}/index-vision`, { method: 'POST', body: JSON.stringify({ force }) }),
  transcribeProject: (id: string, opts: { clip_ids?: string[]; model_size: string; language: string; force?: boolean }) =>
    req<JobInfo>(`/api/projects/${id}/transcribe`, { method: 'POST', body: JSON.stringify(opts) }),
  runPipeline: (
    id: string,
    opts: { run_vision: boolean; run_transcribe: boolean; whisper_model: string; language: string }
  ) => req<JobInfo>(`/api/projects/${id}/pipeline`, { method: 'POST', body: JSON.stringify(opts) }),

  listJobs: (projectId: string) => req<JobInfo[]>(`/api/projects/${projectId}/jobs`),
  getJob: (jobId: string) => req<JobInfo>(`/api/jobs/${jobId}`),

  listClips: (projectId: string) => req<ClipItem[]>(`/api/projects/${projectId}/clips`),
  getClip: (clipId: string) => req<ClipItem>(`/api/clips/${clipId}`),
  patchClip: (clipId: string, body: Record<string, any>) =>
    req<ClipItem>(`/api/clips/${clipId}`, { method: 'PATCH', body: JSON.stringify(body) }),
  batchPatchClips: (projectId: string, body: Record<string, any>) =>
    req<{ updated: number; job: JobInfo | null }>(`/api/projects/${projectId}/batch-update`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  createSubclip: (clipId: string, start_sec: number, end_sec: number, label: string) =>
    req<any>(`/api/clips/${clipId}/subclips`, { method: 'POST', body: JSON.stringify({ start_sec, end_sec, label }) }),
  deleteSegment: (segId: string) => req<{ ok: boolean }>(`/api/segments/${segId}`, { method: 'DELETE' }),

  visualSearch: (projectId: string, query: string, top_k = 30) =>
    req<{ query: string; count: number; results: VisualSearchHit[] }>(`/api/projects/${projectId}/search/visual`, {
      method: 'POST',
      body: JSON.stringify({ query, top_k }),
    }),
  similarClips: (projectId: string, clipId: string) =>
    req<{ clip_id: string; results: any[] }>(`/api/projects/${projectId}/clips/${clipId}/similar`),
  searchTranscripts: (projectId: string, q = '') =>
    req<{ query: string; count: number; results: TranscriptItem[] }>(
      `/api/projects/${projectId}/search/transcript?q=${encodeURIComponent(q)}`
    ),
  patchTranscript: (transcriptId: string, included: boolean) =>
    req<{ ok: boolean; included: boolean }>(`/api/transcripts/${transcriptId}`, {
      method: 'PATCH',
      body: JSON.stringify({ included }),
    }),
  autoCutPreview: (
    clipId: string,
    opts: { threshold_db: number; min_silence_ms: number; pad_before_ms: number; pad_after_ms: number; use_transcript_if_available: boolean }
  ) => req<AutoCutResult>(`/api/clips/${clipId}/auto-cut-preview`, { method: 'POST', body: JSON.stringify(opts) }),

  generateProxies: (projectId: string, opts: Record<string, any>) =>
    req<JobInfo>(`/api/projects/${projectId}/proxies`, { method: 'POST', body: JSON.stringify(opts) }),

  exportPremiere: (projectId: string, opts: Record<string, any>) =>
    req<PremiereExportResult>(`/api/projects/${projectId}/export/premiere`, { method: 'POST', body: JSON.stringify(opts) }),
  exportContactSheet: (projectId: string) =>
    req<{ html_path: string; html_filename: string; clip_count: number }>(
      `/api/projects/${projectId}/export/contact-sheet`,
      { method: 'POST' }
    ),
  exportEdl: (projectId: string) =>
    req<{ edl_path: string; edl_filename: string; events: number }>(
      `/api/projects/${projectId}/export/edl`,
      { method: 'POST' }
    ),
  exportClipSrt: (clipId: string) =>
    req<{ srt_path: string; srt_filename: string; lines: number }>(`/api/clips/${clipId}/export/srt`, { method: 'POST' }),
}

export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  let v = bytes
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i++
  }
  return `${v.toFixed(i >= 3 ? 2 : 1)} ${units[i]}`
}

export function formatDuration(sec: number): string {
  if (!sec || sec < 0) return '00:00'
  const s = Math.floor(sec)
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const r = s % 60
  if (h > 0) return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`
  return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`
}

export function formatTimecode(sec: number, fps = 25): string {
  if (!sec || sec < 0) return '00:00:00'
  const total = Math.max(0, sec)
  const m = Math.floor(total / 60)
  const s = Math.floor(total % 60)
  const f = Math.min(Math.round(fps) - 1, Math.floor((total - Math.floor(total)) * fps))
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}:${String(f).padStart(2, '0')}`
}
