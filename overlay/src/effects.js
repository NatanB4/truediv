import { computed, getCurrentScope, inject, onScopeDispose, ref, shallowRef, toValue, watch } from 'vue';

const MOTION_QUERY = '(prefers-reduced-motion: reduce)';
const COUNT_MIN_MS = 400;
const COUNT_MAX_MS = 1100;
const COUNT_FULL_DISTANCE = 10;
const EFFECT_LIFETIME_MS = 530;

// A paleta vai do cinza do texto secundário ao verde de lucro, bege Divine e branco de destaque do DS v1.2.
const GAIN_TIERS = [
  { name: 'neutral', min: 0, pixels: 3, shift: 0 },
  { name: 'green', min: 0.35, pixels: 7, shift: 0 },
  { name: 'gold', min: 2.5, pixels: 12, shift: 1.5 },
  { name: 'red', min: 9, pixels: 20, shift: 3 },
];
const DIVINE_TIER = GAIN_TIERS.find(({ name }) => name === 'gold');
const LOSS_TIER = { name: 'loss', pixels: 0, shift: 1.5 };

export const REDUCED_MOTION = Symbol('reduced motion');

export function prefersReducedMotion(settings, system) {
  return toValue(settings)?.motion === 'reduced' || (system ?? Boolean(globalThis.matchMedia?.(MOTION_QUERY).matches));
}

export function useReducedMotion(settings) {
  const query = globalThis.matchMedia?.(MOTION_QUERY);
  const system = ref(Boolean(query?.matches));
  if (query && getCurrentScope()) {
    const update = () => (system.value = query.matches);
    query.addEventListener('change', update);
    onScopeDispose(() => query.removeEventListener('change', update));
  }
  return computed(() => prefersReducedMotion(settings, system.value));
}

export function injectReducedMotion() {
  return inject(REDUCED_MOTION, useReducedMotion, true);
}

function gainTier(divine) {
  return GAIN_TIERS.findLast(({ min }) => divine >= min) ?? GAIN_TIERS[0];
}

export function tierOf(divine, reference) {
  // A revelação mede os drops pela mediana do mapa. Uma mediana equivale à entrada na faixa Divine.
  const comparable = reference > 0 ? (divine / reference) * DIVINE_TIER.min : divine;
  return gainTier(comparable).name;
}

export function useCountUp(target, duration, resetKey) {
  const value = () => toValue(target);
  const key = () => toValue(resetKey);
  const reduced = injectReducedMotion();
  const shown = ref(value());
  let frame;

  function cancel() {
    if (frame === undefined) return;
    cancelAnimationFrame(frame);
    frame = undefined;
  }

  watch([value, key, reduced], ([end, run, reduce], [, previousRun]) => {
    cancel();
    const start = shown.value;
    const hint = toValue(duration);
    if (reduce || run !== previousRun || start === end || hint === 0) {
      shown.value = end;
      return;
    }

    const timed = Number.isFinite(hint) && hint > 0;
    const distance = Math.min(Math.abs(end - start) / COUNT_FULL_DISTANCE, 1);
    const span = timed ? hint : COUNT_MIN_MS + distance * (COUNT_MAX_MS - COUNT_MIN_MS);
    // A duração da revelação já começa antes do primeiro frame, junto com o item.
    let started = timed ? performance.now() : undefined;

    function tick(now) {
      started ??= now;
      const progress = Math.max(0, Math.min((now - started) / span, 1));
      if (progress === 1) {
        shown.value = end;
        frame = undefined;
        return;
      }
      shown.value = start + (end - start) * (1 - (1 - progress) ** 3);
      frame = requestAnimationFrame(tick);
    }

    frame = requestAnimationFrame(tick);
  });
  onScopeDispose(cancel);
  return shown;
}

function pixel(tier, sequence, index) {
  const angle = 2 * Math.PI * (index / tier.pixels + sequence * 0.17);
  const reach = 11 + (index % 4) * 5 + tier.shift * 3;
  return {
    id: sequence + '-' + index,
    tier: tier.name,
    style: {
      '--pixel-x': Math.round(Math.cos(angle) * reach) + 'px',
      '--pixel-y': Math.round(Math.sin(angle) * reach * 0.68) + 'px',
      '--pixel-size': 2 + (index % 3) + 'px',
      '--pixel-duration': 295 + (index % 4) * 54 + 'ms',
    },
  };
}

export function useBoom() {
  const reduced = injectReducedMotion();
  const tier = ref(null);
  const active = shallowRef(null);
  const particles = shallowRef([]);
  const pulse = computed(() => active.value !== null && active.value !== LOSS_TIER);
  const shake = computed(() => Boolean(active.value?.shift));
  const shift = computed(() => (active.value?.shift ?? 0) + 'px');
  let expiry;
  let sequence = 0;

  function clear() {
    if (expiry !== undefined) clearTimeout(expiry);
    expiry = undefined;
    active.value = null;
    particles.value = [];
  }

  function reset() {
    clear();
    tier.value = null;
  }

  function fire(delta) {
    if (!Number.isFinite(delta) || delta === 0) return;
    clear();
    const next = delta < 0 ? LOSS_TIER : gainTier(delta);
    tier.value = next.name;
    if (reduced.value) return;

    active.value = next;
    sequence += 1;
    particles.value = Array.from({ length: next.pixels }, (_, index) => pixel(next, sequence, index));
    expiry = setTimeout(clear, EFFECT_LIFETIME_MS);
  }

  watch(reduced, (reduce) => {
    if (reduce) clear();
  });
  onScopeDispose(reset);
  return { fire, pulse, shake, particles, tier, shift, reset };
}
