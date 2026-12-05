export interface SystemInfo {
  app: string
  version: string
  app_root: string
  ffmpeg_ready: boolean
  torch_version: string
  cuda_available: boolean
  gpu_name: string
  vram_total_gb: number
  vram_free_gb: number
  low_vram_mode: boolean
  disk_free_gb: number
  disk_total_gb: number
  luts_count: number
  exports_dir: string
  proxies_dir: string
  premiere_scripts_dir: string
  vision: {
    model_id: string
    loaded: boolean
    device: string
    cuda_available: boolean
    gpu_name: string
  }
  whisper: {
    loaded_models: string[]
    default_model: string
    device: string
  }
}

export interface ProjectSummary {
  id: string
  name: string
  root_folders: string[]
  created_at: number
  updated_at: number
  clip_count?: number
  total_size?: number
  total_duration?: number
  analyzed_count?: number
  embedded_count?: number
  transcribed_count?: number
  proxy_count?: number
  tier_a_count?: number
  reject_count?: number
}

export interface QCPoint {
  t: number
  sharpness: number
  stability: number
  exposure: number
  overall: number
  luma_ire: number
  clip_pct: number
  crush_pct: number
  motion: number
  jitter: number
  status: 'good' | 'warn' | 'bad'
  flags: string[]
  cut: boolean
}

export interface ClipSegment {
  id: string
  clip_id: string
  seg_type: 'scene' | 'usable' | 'junk' | 'subclip' | 'speech' | 'silence'
  start_sec: number
  end_sec: number
  label: string
  reason: string
  score: number
  included: boolean
  track_hint: string
}

export interface TranscriptItem {
  id: string
  clip_id: string
  seq_index: number
  start_sec: number
  end_sec: number
  text: string
  language: string
  confidence: number
  included: boolean
  file_name?: string
  tier?: string
  duration?: number
}

export interface ClipItem {
  id: string
  project_id: string
  file_path: string
  file_name: string
  relative_path: string
  file_size: number
  folder_group: string
  card_name: string
  camera_make: string
  camera_model: string
  lens_model: string
  log_profile: string
  log_confidence: number
  assigned_lut: string
  codec: string
  pix_fmt: string
  bit_depth: number
  width: number
  height: number
  fps_num: number
  fps_den: number
  fps_float: number
  duration: number
  total_frames: number
  start_tc: string
  audio_channels: number
  audio_sample_rate: number
  audio_codec: string
  creation_time: string
  camera_flag: string
  rating: number
  tier: 'A' | 'B' | 'C' | 'REJECT' | 'PENDING'
  is_favorite: boolean
  is_rejected: boolean
  in_point: number | null
  out_point: number | null
  notes: string
  sharpness_score: number | null
  stability_score: number | null
  exposure_score: number | null
  overall_score: number | null
  clip_issues: string[]
  shot_tags: string[]
  take_group_id: string
  proxy_path: string
  proxy_status: 'NONE' | 'RUNNING' | 'DONE' | 'ERROR'
  thumb_path: string
  sprite_path: string
  sprite_cols: number
  sprite_rows: number
  waveform: number[]
  qc_timeline: QCPoint[]
  analyzed_at: number | null
  embedded_at: number | null
  transcribed_at: number | null
  segments?: ClipSegment[]
  transcripts?: TranscriptItem[]
}

export interface JobInfo {
  id: string
  project_id: string
  job_type: string
  status: 'queued' | 'running' | 'done' | 'failed'
  progress: number
  completed_items: number
  total_items: number
  current_item: string
  message: string
  result: Record<string, any>
  error: string
  created_at: number
  updated_at: number
}

export interface LutInfo {
  filename: string
  title: string
  category: 'builtin' | 'custom'
  path: string
}

export interface LogProfileInfo {
  name: string
  id: string
  brand: string
  short: string
  lut_file: string
  mid_gray_ire: number
  black_floor_ire: number
  clip_ire: number
  is_log: boolean
}

export interface VisualSearchHit {
  clip_id: string
  file_name: string
  duration: number
  tier: string
  log_profile: string
  best_score: number
  best_timestamp: number
  match_pct: number
  moments: {
    keyframe_id: string
    timestamp_sec: number
    score: number
    image_path: string
  }[]
}

export interface AutoCutResult {
  clip_id: string
  duration: number
  kept_sec: number
  saved_sec: number
  saved_pct: number
  keep: { start_sec: number; end_sec: number; label: string }[]
  cut: { start_sec: number; end_sec: number; label: string }[]
}

export interface PremiereExportResult {
  xml_path: string
  xml_filename: string
  srt_path: string
  srt_filename: string
  mode: string
  sequence_name: string
  clip_count: number
  placed_segments: number
  sequence_duration_sec: number
  sequence_fps: number
}
