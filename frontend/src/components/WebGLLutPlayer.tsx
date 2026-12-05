import React, { useEffect, useRef, useState } from 'react'
import { api } from '../api'

interface WebGLLutPlayerProps {
  videoUrl: string
  lutFilename: string
  lutEnabled: boolean
  lutIntensity: number // 0..1
  splitWipe: boolean
  falseColor: boolean
  videoRef: React.RefObject<HTMLVideoElement | null>
  onTimeUpdate: (t: number) => void
  onLoadedMetadata: (dur: number) => void
  onPlayStateChange: (playing: boolean) => void
}

const VERT_SRC = `
attribute vec2 a_pos;
attribute vec2 a_uv;
varying vec2 v_uv;
void main() {
  gl_Position = vec4(a_pos, 0.0, 1.0);
  v_uv = a_uv;
}
`

// High-precision trilinear 3D LUT sampling packed in a 2D atlas (width = N*N, height = N)
// Plus interactive split-wipe comparison & ARRI/Atomos-style False Color exposure monitor!
const FRAG_SRC = `
precision highp float;
uniform sampler2D u_video;
uniform sampler2D u_lut;
uniform float u_lutSize;
uniform float u_hasLut;
uniform float u_intensity;
uniform float u_splitX;       // < 0 means disabled; 0..1 means left=RAW Log, right=LUT
uniform float u_falseColor;   // 1.0 enables IRE False Color scope
varying vec2 v_uv;

vec3 sampleLut3D(vec3 rgb, float N) {
  vec3 c = clamp(rgb, 0.0, 1.0);
  float bScaled = c.b * (N - 1.0);
  float b0 = floor(bScaled);
  float b1 = min(N - 1.0, b0 + 1.0);
  float bf = bScaled - b0;

  float rCoord = (c.r * (N - 1.0) + 0.5) / (N * N);
  float gCoord = (c.g * (N - 1.0) + 0.5) / N;

  vec2 uv0 = vec2(b0 / N + rCoord, gCoord);
  vec2 uv1 = vec2(b1 / N + rCoord, gCoord);

  vec3 col0 = texture2D(u_lut, uv0).rgb;
  vec3 col1 = texture2D(u_lut, uv1).rgb;
  return mix(col0, col1, bf);
}

vec3 ireFalseColor(float ire) {
  if (ire < 0.05) return vec3(0.45, 0.05, 0.65);       // Purple: crushed black
  if (ire < 0.14) return vec3(0.08, 0.28, 0.85);       // Blue: deep shadow
  if (ire < 0.38) return vec3(ire * 0.85);             // Neutral gray
  if (ire < 0.48) return vec3(0.18, 0.78, 0.32);       // Green: 18% middle gray (Log / 709)
  if (ire < 0.54) return vec3(ire * 0.9);
  if (ire < 0.62) return vec3(0.95, 0.58, 0.72);       // Pink: Caucasian/Asian skin highlight
  if (ire < 0.82) return vec3(ire * 0.92);
  if (ire < 0.92) return vec3(0.98, 0.84, 0.12);       // Yellow: near highlight rolloff
  return vec3(0.96, 0.14, 0.14);                       // Red: clipped highlight!
}

void main() {
  vec3 raw = texture2D(u_video, v_uv).rgb;
  if (u_falseColor > 0.5) {
    float luma = dot(raw, vec3(0.2126, 0.7152, 0.0722));
    gl_FragColor = vec4(ireFalseColor(luma), 1.0);
    return;
  }

  bool applyHere = (u_hasLut > 0.5) && (u_splitX < 0.0 || v_uv.x >= u_splitX);
  vec3 outCol = raw;
  if (applyHere) {
    vec3 graded = sampleLut3D(raw, u_lutSize);
    outCol = mix(raw, graded, u_intensity);
  }
  gl_FragColor = vec4(outCol, 1.0);
}
`

const lutAtlasCache = new Map<string, { size: number; width: number; height: number; pixels: Uint8Array }>()

function decodeBase64ToUint8(b64: string): Uint8Array {
  const bin = atob(b64)
  const arr = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i)
  return arr
}

export const WebGLLutPlayer: React.FC<WebGLLutPlayerProps> = ({
  videoUrl,
  lutFilename,
  lutEnabled,
  lutIntensity,
  splitWipe,
  falseColor,
  videoRef,
  onTimeUpdate,
  onLoadedMetadata,
  onPlayStateChange,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const containerRef = useRef<HTMLDivElement | null>(null)
  const glStateRef = useRef<{
    gl: WebGLRenderingContext
    program: WebGLProgram
    videoTex: WebGLTexture
    lutTex: WebGLTexture
    lutSize: number
    hasLut: boolean
  } | null>(null)

  const [wipeX, setWipeX] = useState(0.5)
  const [draggingWipe, setDraggingWipe] = useState(false)
  const [webglOk, setWebglOk] = useState(true)
  const [lutReady, setLutReady] = useState(false)

  // Keep latest render params in ref so requestAnimationFrame loop reads fresh values with zero re-init
  const paramsRef = useRef({ lutEnabled, lutIntensity, splitWipe, wipeX, falseColor })
  paramsRef.current = { lutEnabled, lutIntensity, splitWipe, wipeX, falseColor }

  // Initialize WebGL context once
  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const gl = canvas.getContext('webgl', { preserveDrawingBuffer: false, premultipliedAlpha: false })
    if (!gl) {
      setWebglOk(false)
      return
    }

    const compile = (type: number, src: string) => {
      const sh = gl.createShader(type)!
      gl.shaderSource(sh, src)
      gl.compileShader(sh)
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
        console.error('Shader error:', gl.getShaderInfoLog(sh))
        return null
      }
      return sh
    }
    const vs = compile(gl.VERTEX_SHADER, VERT_SRC)
    const fs = compile(gl.FRAGMENT_SHADER, FRAG_SRC)
    if (!vs || !fs) {
      setWebglOk(false)
      return
    }
    const program = gl.createProgram()!
    gl.attachShader(program, vs)
    gl.attachShader(program, fs)
    gl.linkProgram(program)
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      setWebglOk(false)
      return
    }
    gl.useProgram(program)

    const buf = gl.createBuffer()
    gl.bindBuffer(gl.ARRAY_BUFFER, buf)
    // Interleaved quad (x, y, u, v) with top-left UV origin matching video element
    gl.bufferData(
      gl.ARRAY_BUFFER,
      new Float32Array([-1, -1, 0, 1, 1, -1, 1, 1, -1, 1, 0, 0, 1, 1, 1, 0]),
      gl.STATIC_DRAW
    )
    const posLoc = gl.getAttribLocation(program, 'a_pos')
    const uvLoc = gl.getAttribLocation(program, 'a_uv')
    gl.enableVertexAttribArray(posLoc)
    gl.vertexAttribPointer(posLoc, 2, gl.FLOAT, false, 16, 0)
    gl.enableVertexAttribArray(uvLoc)
    gl.vertexAttribPointer(uvLoc, 2, gl.FLOAT, false, 16, 8)

    const makeTex = () => {
      const t = gl.createTexture()!
      gl.bindTexture(gl.TEXTURE_2D, t)
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR)
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR)
      return t
    }
    const videoTex = makeTex()
    const lutTex = makeTex()

    gl.uniform1i(gl.getUniformLocation(program, 'u_video'), 0)
    gl.uniform1i(gl.getUniformLocation(program, 'u_lut'), 1)

    glStateRef.current = { gl, program, videoTex, lutTex, lutSize: 33, hasLut: false }

    let rafId = 0
    const draw = () => {
      const st = glStateRef.current
      const vid = videoRef.current
      if (st && vid && vid.readyState >= 2 && vid.videoWidth > 0) {
        const vw = vid.videoWidth
        const vh = vid.videoHeight
        if (canvas.width !== vw || canvas.height !== vh) {
          canvas.width = vw
          canvas.height = vh
          st.gl.viewport(0, 0, vw, vh)
        }
        const p = paramsRef.current
        st.gl.activeTexture(st.gl.TEXTURE0)
        st.gl.bindTexture(st.gl.TEXTURE_2D, st.videoTex)
        try {
          st.gl.texImage2D(st.gl.TEXTURE_2D, 0, st.gl.RGBA, st.gl.RGBA, st.gl.UNSIGNED_BYTE, vid)
        } catch {
          // ignore transient frame read
        }
        st.gl.uniform1f(st.gl.getUniformLocation(st.program, 'u_lutSize'), st.lutSize)
        st.gl.uniform1f(st.gl.getUniformLocation(st.program, 'u_hasLut'), st.hasLut && p.lutEnabled ? 1.0 : 0.0)
        st.gl.uniform1f(st.gl.getUniformLocation(st.program, 'u_intensity'), p.lutIntensity)
        st.gl.uniform1f(st.gl.getUniformLocation(st.program, 'u_splitX'), p.splitWipe ? p.wipeX : -1.0)
        st.gl.uniform1f(st.gl.getUniformLocation(st.program, 'u_falseColor'), p.falseColor ? 1.0 : 0.0)
        st.gl.drawArrays(st.gl.TRIANGLE_STRIP, 0, 4)
      }
      rafId = requestAnimationFrame(draw)
    }
    rafId = requestAnimationFrame(draw)
    return () => {
      cancelAnimationFrame(rafId)
      glStateRef.current = null
    }
  }, [videoRef])

  // Upload active .cube 3D LUT atlas whenever lutFilename changes
  useEffect(() => {
    let cancelled = false
    const load = async () => {
      const st = glStateRef.current
      if (!st) return
      if (!lutFilename) {
        st.hasLut = false
        setLutReady(false)
        return
      }
      try {
        let entry = lutAtlasCache.get(lutFilename)
        if (!entry) {
          const payload = await api.getLutWebGL(lutFilename)
          entry = {
            size: payload.size,
            width: payload.width,
            height: payload.height,
            pixels: decodeBase64ToUint8(payload.rgba_base64),
          }
          lutAtlasCache.set(lutFilename, entry)
        }
        if (cancelled || !glStateRef.current) return
        const { gl, lutTex } = glStateRef.current
        gl.activeTexture(gl.TEXTURE1)
        gl.bindTexture(gl.TEXTURE_2D, lutTex)
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, entry.width, entry.height, 0, gl.RGBA, gl.UNSIGNED_BYTE, entry.pixels)
        glStateRef.current.lutSize = entry.size
        glStateRef.current.hasLut = true
        setLutReady(true)
      } catch (e) {
        console.warn('LUT upload failed:', e)
        if (glStateRef.current) glStateRef.current.hasLut = false
        setLutReady(false)
      }
    }
    load()
    return () => {
      cancelled = true
    }
  }, [lutFilename])

  const updateWipeFromEvent = (clientX: number) => {
    const el = containerRef.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    const x = Math.max(0.05, Math.min(0.95, (clientX - rect.left) / Math.max(1, rect.width)))
    setWipeX(x)
  }

  return (
    <div
      ref={containerRef}
      className="relative w-full aspect-video min-h-[240px] shrink-0 bg-black rounded-lg overflow-hidden border border-zinc-800 select-none group"
      onMouseMove={(e) => {
        if (draggingWipe && splitWipe) updateWipeFromEvent(e.clientX)
      }}
      onMouseUp={() => setDraggingWipe(false)}
      onMouseLeave={() => setDraggingWipe(false)}
    >
      {/* Hidden source video driving WebGL texture (visible fallback if WebGL fails) */}
      <video
        ref={videoRef}
        src={videoUrl}
        crossOrigin="anonymous"
        playsInline
        preload="auto"
        className={webglOk ? 'absolute w-px h-px opacity-0 pointer-events-none' : 'w-full h-full object-contain'}
        onTimeUpdate={(e) => onTimeUpdate(e.currentTarget.currentTime)}
        onLoadedMetadata={(e) => onLoadedMetadata(e.currentTarget.duration)}
        onPlay={() => onPlayStateChange(true)}
        onPause={() => onPlayStateChange(false)}
      />

      {webglOk && (
        <canvas
          ref={canvasRef}
          onClick={() => {
            const v = videoRef.current
            if (!v) return
            if (v.paused) v.play().catch(() => {})
            else v.pause()
          }}
          className="w-full h-full object-contain cursor-pointer"
        />
      )}

      {/* Split Wipe Comparison Handle */}
      {webglOk && splitWipe && lutEnabled && lutReady && !falseColor && (
        <>
          <div
            style={{ left: `${wipeX * 100}%` }}
            onMouseDown={(e) => {
              e.stopPropagation()
              setDraggingWipe(true)
            }}
            className="absolute top-0 bottom-0 w-0.5 bg-amber-400 cursor-ew-resize z-20 shadow-[0_0_10px_rgba(245,158,11,0.8)]"
          >
            <div className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-7 h-7 rounded-full bg-amber-500 text-zinc-950 font-bold text-xs flex items-center justify-center shadow-lg border-2 border-zinc-950">
              ⇄
            </div>
          </div>
          <div className="absolute top-2.5 left-3 px-2 py-0.5 rounded bg-black/70 text-[11px] font-mono text-zinc-300 border border-zinc-700/70 pointer-events-none">
            原灰片 (RAW LOG)
          </div>
          <div className="absolute top-2.5 right-3 px-2 py-0.5 rounded bg-amber-500/20 text-[11px] font-mono text-amber-300 border border-amber-500/40 pointer-events-none">
            Rec.709 还原 ({Math.round(lutIntensity * 100)}%)
          </div>
        </>
      )}

      {/* False Color Legend Overlay */}
      {falseColor && (
        <div className="absolute top-2.5 left-3 flex items-center gap-1.5 px-2.5 py-1 rounded bg-black/80 border border-zinc-700 text-[10px] font-mono pointer-events-none">
          <span className="text-zinc-300 font-semibold mr-1">伪彩曝光:</span>
          <span className="px-1 rounded bg-purple-700 text-white">死黑&lt;5</span>
          <span className="px-1 rounded bg-blue-700 text-white">暗部</span>
          <span className="px-1 rounded bg-emerald-600 text-white">中灰41%</span>
          <span className="px-1 rounded bg-pink-400 text-zinc-950">肤色55%</span>
          <span className="px-1 rounded bg-yellow-400 text-zinc-950">高光85%</span>
          <span className="px-1 rounded bg-red-600 text-white">过曝&gt;92%</span>
        </div>
      )}

      {!splitWipe && !falseColor && (
        <div className="absolute top-2.5 right-3 px-2 py-0.5 rounded bg-black/65 text-[11px] font-mono text-zinc-300 border border-zinc-800 pointer-events-none">
          {lutEnabled && lutReady ? `LUT: ${lutFilename.replace('.cube', '')}` : 'RAW 原片预览'}
        </div>
      )}
    </div>
  )
}
