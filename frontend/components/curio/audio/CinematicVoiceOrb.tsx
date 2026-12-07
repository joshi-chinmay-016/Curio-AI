"use client";

import React, { memo, useEffect, useRef } from "react";

export type VoiceOrbState = "idle" | "listening" | "thinking" | "speaking" | "paused";
export type VoiceOrbCharacter = "STUDENT" | "TEACHER" | "PROFESSOR";

export interface CinematicVoiceOrbProps {
  state: VoiceOrbState;
  character: VoiceOrbCharacter;
  audioLevel?: number;
  prefersReducedMotion?: boolean;
  variant?: "halo" | "focus";
  className?: string;
}

type RGB = [number, number, number];

interface Palette {
  primary: RGB;
  secondary: RGB;
  tertiary: RGB;
}

const CHARACTER_PALETTES: Record<VoiceOrbCharacter, Palette> = {
  STUDENT: {
    primary: [58, 99, 255], // #3A63FF Cobalt
    secondary: [56, 189, 248], // #38BDF8 Cyan
    tertiary: [129, 140, 248], // #818CF8 Indigo
  },
  TEACHER: {
    primary: [255, 107, 26], // #FF6B1A Warm Amber
    secondary: [245, 158, 11], // #F59E0B Gold Amber
    tertiary: [251, 146, 60], // #FB923C Soft Coral
  },
  PROFESSOR: {
    primary: [148, 163, 184], // #94A3B8 Slate Silver
    secondary: [245, 185, 66], // #F5B942 Warm Brass Gold
    tertiary: [203, 213, 225], // #CBD5E1 Cool Steel
  },
};

const STATE_ACCENTS: Record<VoiceOrbState, { tint: RGB; blend: number }> = {
  idle: { tint: [56, 189, 248], blend: 0.08 },
  listening: { tint: [244, 63, 94], blend: 0.62 }, // #F43F5E Crimson Pulse
  thinking: { tint: [168, 85, 247], blend: 0.42 }, // #A855F7 Violet Swirl
  speaking: { tint: [16, 185, 129], blend: 0.68 }, // #10B981 Emerald
  paused: { tint: [100, 116, 139], blend: 0.72 }, // Muted Slate
};

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

function lerpRGB(c1: RGB, c2: RGB, t: number): RGB {
  return [
    Math.round(lerp(c1[0], c2[0], t)),
    Math.round(lerp(c1[1], c2[1], t)),
    Math.round(lerp(c1[2], c2[2], t)),
  ];
}

function rgba(c: RGB, alpha: number): string {
  return `rgba(${c[0]}, ${c[1]}, ${c[2]}, ${Math.max(0, Math.min(1, alpha)).toFixed(3)})`;
}

interface Particle {
  angle: number;
  radiusRatio: number;
  speed: number;
  size: number;
  phase: number;
  layer: number;
}

function createParticles(count: number): Particle[] {
  const list: Particle[] = [];
  for (let i = 0; i < count; i++) {
    list.push({
      angle: (i / count) * Math.PI * 2,
      radiusRatio: 0.76 + ((i * 37) % 100) * 0.0042,
      speed: (i % 2 === 0 ? 1 : -1) * (0.18 + ((i * 19) % 10) * 0.03),
      size: 1.1 + ((i * 13) % 5) * 0.42,
      phase: (i * 1.37) % (Math.PI * 2),
      layer: i % 3,
    });
  }
  return list;
}

export const CinematicVoiceOrb = memo(function CinematicVoiceOrb({
  state,
  character,
  audioLevel = 0,
  prefersReducedMotion = false,
  variant = "halo",
  className = "",
}: CinematicVoiceOrbProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const propsRef = useRef({
    state,
    character,
    audioLevel,
    prefersReducedMotion,
    variant,
  });

  propsRef.current = {
    state,
    character,
    audioLevel,
    prefersReducedMotion,
    variant,
  };

  useEffect(() => {
    if (typeof window === "undefined") return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const particles = createParticles(26);
    let rafId = 0;
    let width = 360;
    let height = 360;
    let dpr = Math.min(window.devicePixelRatio || 1, 2);

    // Smoothly interpolated live parameters
    let currentLevel = 0;
    let currentP1: RGB = [...CHARACTER_PALETTES[propsRef.current.character].primary];
    let currentP2: RGB = [...CHARACTER_PALETTES[propsRef.current.character].secondary];
    let currentP3: RGB = [...CHARACTER_PALETTES[propsRef.current.character].tertiary];
    let currentSpeed = 1;
    let currentAlpha = 1;
    let time = 0;
    let lastTs = performance.now();

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        width = rect.width;
        height = rect.height;
      }
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.floor(width * dpr));
      canvas.height = Math.max(1, Math.floor(height * dpr));
    };

    resize();

    let resizeObserver: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      resizeObserver = new ResizeObserver(() => resize());
      resizeObserver.observe(canvas);
    }

    const drawFourierRing = (
      cx: number,
      cy: number,
      baseR: number,
      t: number,
      amp: number,
      freqA: number,
      freqB: number,
      phaseOffset: number,
      strokeColor: string,
      lineWidth: number,
      glowColor?: string,
      fillGradient?: CanvasGradient
    ) => {
      const steps = 128;
      ctx.beginPath();
      for (let i = 0; i <= steps; i++) {
        const theta = (i / steps) * Math.PI * 2;
        const w1 = Math.sin(theta * freqA + t * 2.1 + phaseOffset);
        const w2 = Math.cos(theta * freqB - t * 1.65 + phaseOffset * 1.4);
        const w3 = Math.sin(theta * (freqA + freqB) + t * 3.2) * 0.45;
        const r = baseR + (w1 * 0.55 + w2 * 0.45 + w3 * 0.3) * amp;
        const x = cx + Math.cos(theta) * r;
        const y = cy + Math.sin(theta) * r;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.closePath();

      if (fillGradient) {
        ctx.fillStyle = fillGradient;
        ctx.fill();
      }

      ctx.save();
      if (glowColor) {
        ctx.shadowColor = glowColor;
        ctx.shadowBlur = 18;
      }
      ctx.strokeStyle = strokeColor;
      ctx.lineWidth = lineWidth;
      ctx.stroke();
      ctx.restore();
    };

    const renderFrame = (now: number, singleFrame: boolean) => {
      const dt = singleFrame ? 0 : Math.min(0.05, (now - lastTs) / 1000);
      lastTs = now;

      const {
        state: orbState,
        character: orbChar,
        audioLevel: rawAudio,
        variant: orbVariant,
      } = propsRef.current;

      const basePalette = CHARACTER_PALETTES[orbChar] || CHARACTER_PALETTES.STUDENT;
      const accent = STATE_ACCENTS[orbState] || STATE_ACCENTS.idle;

      const targetP1 = lerpRGB(basePalette.primary, accent.tint, accent.blend);
      const targetP2 = lerpRGB(basePalette.secondary, accent.tint, accent.blend * 0.55);
      const targetP3 = basePalette.tertiary;

      const normalizedAudio = Math.max(0, Math.min(1, (rawAudio || 0) / 100));
      const targetLevel =
        orbState === "speaking"
          ? 0.45 + 0.3 * Math.abs(Math.sin(time * 5.8) * Math.cos(time * 2.7))
          : orbState === "listening"
          ? Math.max(0.18, normalizedAudio)
          : orbState === "thinking"
          ? 0.34
          : orbState === "paused"
          ? 0.04
          : 0.1;

      const targetSpeed =
        orbState === "thinking"
          ? 2.8
          : orbState === "speaking"
          ? 1.9
          : orbState === "listening"
          ? 1.35 + normalizedAudio * 1.4
          : orbState === "paused"
          ? 0.18
          : 0.72;

      const targetAlpha = orbState === "paused" ? 0.36 : 1;

      const smoothFactor = singleFrame ? 1 : 0.085;
      currentLevel = lerp(currentLevel, targetLevel, smoothFactor);
      currentSpeed = lerp(currentSpeed, targetSpeed, smoothFactor);
      currentAlpha = lerp(currentAlpha, targetAlpha, smoothFactor);
      currentP1 = lerpRGB(currentP1, targetP1, smoothFactor);
      currentP2 = lerpRGB(currentP2, targetP2, smoothFactor);
      currentP3 = lerpRGB(currentP3, targetP3, smoothFactor);

      time += dt * currentSpeed;

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);

      const cx = width * 0.5;
      const cy = height * 0.5;
      const minDim = Math.min(width, height);
      const baseRadius = minDim * (orbVariant === "focus" ? 0.29 : 0.33);
      const breath = singleFrame ? 0 : Math.sin(time * 1.35) * (minDim * 0.012);
      const energyRadius = baseRadius + breath + currentLevel * (minDim * 0.032);

      ctx.save();
      ctx.globalAlpha = currentAlpha;
      ctx.globalCompositeOperation = "screen";

      // 1. Volumetric Plasma Aurora Blobs
      const plasmaNodes = [
        {
          ox: Math.cos(time * 0.65) * (minDim * 0.065),
          oy: Math.sin(time * 0.8) * (minDim * 0.055),
          r: energyRadius * 1.48,
          color: currentP1,
          a: orbVariant === "focus" ? 0.36 : 0.24,
        },
        {
          ox: Math.cos(time * 0.9 + 2.1) * (minDim * 0.075),
          oy: Math.sin(time * 0.7 + 1.4) * (minDim * 0.06),
          r: energyRadius * 1.32,
          color: currentP2,
          a: orbVariant === "focus" ? 0.3 : 0.19,
        },
        {
          ox: Math.sin(time * 0.55 + 4.2) * (minDim * 0.05),
          oy: Math.cos(time * 0.6 + 3.1) * (minDim * 0.07),
          r: energyRadius * 1.18,
          color: currentP3,
          a: orbVariant === "focus" ? 0.25 : 0.14,
        },
      ];

      for (const blob of plasmaNodes) {
        const g = ctx.createRadialGradient(
          cx + blob.ox,
          cy + blob.oy,
          blob.r * 0.05,
          cx + blob.ox,
          cy + blob.oy,
          blob.r
        );
        g.addColorStop(0, rgba(blob.color, blob.a));
        g.addColorStop(0.55, rgba(blob.color, blob.a * 0.35));
        g.addColorStop(1, rgba(blob.color, 0));
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(cx + blob.ox, cy + blob.oy, blob.r, 0, Math.PI * 2);
        ctx.fill();
      }

      // 2. Central Luminous Core (subtler in halo mode so character reads crisply, vivid in focus mode)
      const coreGrad = ctx.createRadialGradient(cx, cy, 0, cx, cy, energyRadius * 0.92);
      if (orbVariant === "focus") {
        coreGrad.addColorStop(0, rgba([255, 255, 255], 0.38));
        coreGrad.addColorStop(0.32, rgba(currentP2, 0.42));
        coreGrad.addColorStop(0.7, rgba(currentP1, 0.22));
        coreGrad.addColorStop(1, rgba(currentP1, 0));
      } else {
        coreGrad.addColorStop(0, rgba(currentP2, 0.16));
        coreGrad.addColorStop(0.55, rgba(currentP1, 0.1));
        coreGrad.addColorStop(1, rgba(currentP1, 0));
      }
      ctx.fillStyle = coreGrad;
      ctx.beginPath();
      ctx.arc(cx, cy, energyRadius * 0.92, 0, Math.PI * 2);
      ctx.fill();

      // 3. Concentric Spectral Fourier Ribbons
      const ringAmp =
        (orbState === "idle" ? 2.5 : orbState === "paused" ? 0.8 : 5.5) +
        currentLevel * (minDim * 0.045);

      const innerFill = ctx.createRadialGradient(
        cx,
        cy,
        energyRadius * 0.3,
        cx,
        cy,
        energyRadius * 1.05
      );
      innerFill.addColorStop(0, rgba(currentP1, 0));
      innerFill.addColorStop(0.82, rgba(currentP1, orbVariant === "focus" ? 0.14 : 0.06));
      innerFill.addColorStop(1, rgba(currentP2, orbVariant === "focus" ? 0.22 : 0.1));

      drawFourierRing(
        cx,
        cy,
        energyRadius * 0.92,
        time,
        ringAmp * 0.75,
        3,
        5,
        0,
        rgba(currentP2, 0.55),
        1.5,
        rgba(currentP2, 0.65),
        innerFill
      );

      drawFourierRing(
        cx,
        cy,
        energyRadius * 1.02,
        -time * 1.15,
        ringAmp,
        4,
        7,
        1.4,
        rgba(currentP1, 0.62),
        1.75,
        rgba(currentP1, 0.55)
      );

      drawFourierRing(
        cx,
        cy,
        energyRadius * 1.13,
        time * 0.8,
        ringAmp * 0.58,
        2,
        6,
        2.9,
        rgba(currentP3, 0.3),
        1
      );

      // 4. Thinking / Active Orbital Interference Arcs
      if (orbState === "thinking" || orbState === "speaking" || orbState === "listening") {
        const arcR = energyRadius * 1.24;
        const arcCount = orbState === "thinking" ? 3 : 2;
        for (let i = 0; i < arcCount; i++) {
          const start = time * (1.4 + i * 0.45) + (i * Math.PI * 2) / arcCount;
          const span = orbState === "thinking" ? 0.95 : 0.65 + currentLevel * 0.4;
          ctx.save();
          ctx.beginPath();
          ctx.arc(cx, cy, arcR, start, start + span);
          ctx.strokeStyle = rgba(i % 2 === 0 ? currentP2 : currentP1, 0.58);
          ctx.lineWidth = 2;
          ctx.lineCap = "round";
          ctx.shadowColor = rgba(currentP2, 0.8);
          ctx.shadowBlur = 12;
          ctx.stroke();
          ctx.restore();
        }
      }

      // 5. Outer Radial Frequency Spokes (48 studio ticks)
      const spokeCount = 48;
      const spokeBaseR = energyRadius * 1.29;
      ctx.lineCap = "round";
      for (let i = 0; i < spokeCount; i++) {
        const theta = (i / spokeCount) * Math.PI * 2 + time * 0.12;
        const wave =
          0.5 +
          0.5 * Math.sin(theta * 6 - time * 3.4) * Math.cos(theta * 3 + time * 2.1);
        const spokeLen =
          2.5 +
          wave * (orbState === "idle" ? 4 : 9) +
          currentLevel * (12 + wave * 12);
        const x1 = cx + Math.cos(theta) * spokeBaseR;
        const y1 = cy + Math.sin(theta) * spokeBaseR;
        const x2 = cx + Math.cos(theta) * (spokeBaseR + spokeLen);
        const y2 = cy + Math.sin(theta) * (spokeBaseR + spokeLen);

        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.strokeStyle = rgba(
          i % 3 === 0 ? currentP2 : currentP1,
          0.18 + wave * 0.25 + currentLevel * 0.35
        );
        ctx.lineWidth = 1.3;
        ctx.stroke();
      }

      // 6. Luminous Orbiting GL Motes
      for (const p of particles) {
        const angle = p.angle + (singleFrame ? 0 : time * p.speed);
        const orbitR =
          energyRadius * p.radiusRatio +
          Math.sin(time * 1.8 + p.phase) * (minDim * 0.025) +
          currentLevel * (minDim * 0.03);
        const px = cx + Math.cos(angle) * orbitR;
        const py = cy + Math.sin(angle) * orbitR;
        const pColor = p.layer === 0 ? currentP2 : p.layer === 1 ? currentP1 : currentP3;
        const pAlpha = 0.28 + 0.42 * (0.5 + 0.5 * Math.sin(time * 2.2 + p.phase));

        const pGrad = ctx.createRadialGradient(px, py, 0, px, py, p.size * 3.2);
        pGrad.addColorStop(0, rgba([255, 255, 255], pAlpha * 0.9));
        pGrad.addColorStop(0.35, rgba(pColor, pAlpha * 0.75));
        pGrad.addColorStop(1, rgba(pColor, 0));

        ctx.fillStyle = pGrad;
        ctx.beginPath();
        ctx.arc(px, py, p.size * 3.2, 0, Math.PI * 2);
        ctx.fill();
      }

      ctx.restore();

      if (!singleFrame && !propsRef.current.prefersReducedMotion) {
        rafId = window.requestAnimationFrame((ts) => renderFrame(ts, false));
      }
    };

    if (propsRef.current.prefersReducedMotion) {
      renderFrame(performance.now(), true);
    } else {
      rafId = window.requestAnimationFrame((ts) => renderFrame(ts, false));
    }

    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      if (resizeObserver) resizeObserver.disconnect();
    };
  }, [prefersReducedMotion, state, character, variant]);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      className={`pointer-events-none block w-full h-full ${className}`}
    />
  );
});
