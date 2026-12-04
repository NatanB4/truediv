// Synthesized UI sound engine (Web Audio API, 100% offline, zero external assets).
// Inspired by the tactile, minimalist aesthetic of https://bencho.dev/sounds for TrueDiv DS v1.2.0.
import { watch } from 'vue';

let enabled = true;
let volume = 0.55;
let audioCtx = null;
// Single output: volume also applies to sounds already playing, and switching off cuts them immediately.
let output = null;
let lastTickAt = 0;

function setUiSound(on, level) {
  enabled = Boolean(on);
  volume = Math.min(1, Math.max(0, Number(level) || 0));
  if (!output) return;
  if (enabled && volume > 0) output.gain.value = volume;
  else {
    output.disconnect();
    output = null;
  }
}

// Wire the engine to preferences (settings.js). Synchronous: the control's own sound already plays at the new volume.
export function bindUiSound(settings) {
  return watch(
    () => [settings.value.uiSound, settings.value.uiVolume],
    ([on, level]) => setUiSound(on, level),
    { immediate: true, flush: 'sync' },
  );
}

function getCtx() {
  if (typeof window === 'undefined') return null;
  const Ctor = window.AudioContext || window.webkitAudioContext;
  if (!Ctor) return null;
  if (!audioCtx) audioCtx = new Ctor();
  if (audioCtx.state === 'suspended') {
    audioCtx.resume().catch(() => {});
  }
  if (!output) {
    output = audioCtx.createGain();
    output.connect(audioCtx.destination);
  }
  output.gain.value = volume;
  return audioCtx;
}

function noiseBurst(ctx, start, duration, freq, q, gainLevel) {
  const length = Math.max(1, Math.floor(ctx.sampleRate * duration));
  const buffer = ctx.createBuffer(1, length, ctx.sampleRate);
  const data = buffer.getChannelData(0);
  for (let i = 0; i < length; i += 1) {
    data[i] = (Math.random() * 2 - 1) * (1 - i / length);
  }
  const src = ctx.createBufferSource();
  src.buffer = buffer;

  const filter = ctx.createBiquadFilter();
  filter.type = 'bandpass';
  filter.frequency.setValueAtTime(freq, start);
  filter.Q.setValueAtTime(q, start);

  const gain = ctx.createGain();
  gain.gain.setValueAtTime(gainLevel, start);
  gain.gain.exponentialRampToValueAtTime(0.0001, start + duration);

  src.connect(filter);
  filter.connect(gain);
  gain.connect(output);
  src.start(start);
  src.stop(start + duration + 0.005);
}

function tone(ctx, { type = 'sine', start, duration, fromHz, toHz, peak }) {
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  osc.type = type;
  osc.frequency.setValueAtTime(fromHz, start);
  if (toHz && toHz !== fromHz) {
    osc.frequency.exponentialRampToValueAtTime(toHz, start + duration);
  }
  gain.gain.setValueAtTime(0.0001, start);
  gain.gain.linearRampToValueAtTime(peak, start + Math.min(0.004, duration * 0.2));
  gain.gain.exponentialRampToValueAtTime(0.0001, start + duration);

  osc.connect(gain);
  gain.connect(output);
  osc.start(start);
  osc.stop(start + duration + 0.01);
}

const SYNTH = {
  click(ctx, t, v) {
    noiseBurst(ctx, t, 0.018, 2200, 1.4, 0.14 * v);
    tone(ctx, { type: 'sine', start: t, duration: 0.028, fromHz: 780, toHz: 420, peak: 0.18 * v });
  },
  clickPrimary(ctx, t, v) {
    noiseBurst(ctx, t, 0.016, 3000, 1.8, 0.16 * v);
    tone(ctx, { type: 'triangle', start: t, duration: 0.036, fromHz: 1050, toHz: 560, peak: 0.22 * v });
  },
  toggleOn(ctx, t, v) {
    noiseBurst(ctx, t, 0.012, 2600, 1.6, 0.1 * v);
    tone(ctx, { type: 'triangle', start: t, duration: 0.048, fromHz: 420, toHz: 680, peak: 0.2 * v });
    tone(ctx, { type: 'sine', start: t + 0.022, duration: 0.045, fromHz: 680, toHz: 860, peak: 0.12 * v });
  },
  toggleOff(ctx, t, v) {
    noiseBurst(ctx, t, 0.012, 1600, 1.2, 0.09 * v);
    tone(ctx, { type: 'triangle', start: t, duration: 0.055, fromHz: 560, toHz: 300, peak: 0.18 * v });
  },
  tab(ctx, t, v) {
    noiseBurst(ctx, t, 0.014, 1800, 2.2, 0.12 * v);
    tone(ctx, { type: 'sine', start: t, duration: 0.02, fromHz: 660, toHz: 520, peak: 0.14 * v });
  },
  open(ctx, t, v) {
    tone(ctx, { type: 'sine', start: t, duration: 0.085, fromHz: 320, toHz: 560, peak: 0.16 * v });
    tone(ctx, { type: 'sine', start: t + 0.025, duration: 0.07, fromHz: 640, toHz: 840, peak: 0.09 * v });
  },
  close(ctx, t, v) {
    tone(ctx, { type: 'sine', start: t, duration: 0.08, fromHz: 480, toHz: 240, peak: 0.16 * v });
  },
  tick(ctx, t, v) {
    noiseBurst(ctx, t, 0.009, 3200, 2.5, 0.1 * v);
    tone(ctx, { type: 'sine', start: t, duration: 0.012, fromHz: 1400, toHz: 1100, peak: 0.08 * v });
  },
  confirm(ctx, t, v) {
    tone(ctx, { type: 'sine', start: t, duration: 0.075, fromHz: 523.25, toHz: 523.25, peak: 0.16 * v });
    tone(ctx, { type: 'sine', start: t + 0.055, duration: 0.11, fromHz: 783.99, toHz: 783.99, peak: 0.18 * v });
  },
};

// Off or zero volume plays nothing (and does not open audio).
export function playUiSound(name) {
  if (!enabled || volume <= 0) return;
  const synth = SYNTH[name];
  if (!synth) return;
  if (name === 'tick') {
    const now = performance.now();
    if (now - lastTickAt < 35) return;
    lastTickAt = now;
  }
  const ctx = getCtx();
  if (ctx) synth(ctx, ctx.currentTime, 1); // volume comes from the output
}
