<script setup>
// Standalone mascot preview (npm run preview:mascot). It uses neither the engine nor
// Electron: poses, bubbles, position in each mode, and a simulator using the real logic.
import { onMounted, reactive, ref } from 'vue';
import { t } from '../i18n/index.js';
import Mascot from '../components/Mascot.vue';
import MascotSettings from '../components/MascotSettings.vue';
import MascotTip from '../components/MascotTip.vue';
import { ALERT_KINDS, DEFAULT_CONFIG, MASCOT_POSES, TIP_KINDS } from '../mascot.js';
import { MASCOT_NAME, TIP_LABEL_KEYS, TIP_LINE_KEYS, TIP_POSES } from '../mascot-texts.js';
import { mascotVisible } from '../mascot-visibility.js';
import { GESTURES } from '../mascot-gestures.js';
import { useMascot } from '../useMascot.js';
import MascotGuide from '../dashboard/MascotGuide.vue';
import { useSettings } from '../settings.js';

// Integer scaling only: 2 = 48 px (overlay), 3 = 72 px (featured).
const SCALES = [2, 3];
// Backgrounds used in visual review: overlay over shadow and over the Hideout's light stone.
const GROUNDS = [
  ['Overlay sobre sombra', '#141414'],
  ['Overlay sobre pedra', '#a09d96'],
];
const POSE_NAME = { idle: 'Parado', tip: 'Dica', alert: 'Alerta', sleep: 'Dormindo', happy: 'Feliz' };
const sample = (kind) => ({
  kind,
  key: `sample:${kind}`,
  level: ALERT_KINDS.has(kind) ? 'alert' : 'tip',
  pose: TIP_POSES[kind],
  text: t(TIP_LINE_KEYS[kind][0]),
  silent: false,
});
const overlayBg = 'linear-gradient(180deg, rgba(17,22,32,0.92), rgba(10,13,20,0.92))';

// ---- Gestures: play a gesture from frames.json on the 72 px Breu ----
const gestureCue = ref(null);
const gesturePose = ref('idle');
const gestureCat = ref(null);
let cueSeq = 0;
// Events through the real path (cue), transitions through pose changes, micro and idle gestures and reactions directly on the component.
function playGesture(name) {
  const { kind, then } = GESTURES[name];
  if (kind === 'event') {
    gesturePose.value = then;
    gestureCue.value = { gesture: name, key: `g${(cueSeq += 1)}`, at: Date.now() };
  } else if (name === 'nod-off') gesturePose.value = 'sleep';
  // When awake, "wake" puts him to sleep first. A second click wakes him up.
  else if (name === 'wake') gesturePose.value = gesturePose.value === 'sleep' ? 'idle' : 'sleep';
  else {
    gesturePose.value = 'idle';
    gestureCat.value?.play(name);
  }
}

// ---- Guide: mock targets with the same data-guide as the dashboard ----
const appSettings = useSettings();
function replayGuide() {
  appSettings.value.mascotMode = 'on';
  appSettings.value.guideSessionId = null;
  const at = Number(new URLSearchParams(window.location.search).get('guideStep') || 0);
  appSettings.value.guideStep = at;
  // Resuming at a step takes the "paused" path ("new" starts at the first step).
  appSettings.value.guide = at ? 'paused' : 'new';
}

// ?play=<gesture> plays a gesture on startup (screenshots with a headless browser).
onMounted(() => {
  const name = new URLSearchParams(window.location.search).get('play');
  if (name && GESTURES[name]) setTimeout(() => playGesture(name), 100);
  if (new URLSearchParams(window.location.search).has('guide')) replayGuide();
});

// ---- Simulator: fake engine state + real useMascot ----
const settings = ref({ mascotMode: 'on', mascotMuted: {}, lootTipDismissed: false });
const mode = ref('extended');
const state = reactive({
  alive: true,
  location: 'hideout',
  runs: [],
  current: null,
  session_info: { id: 1, name: 'Sessão 1' },
});
let clockOffset = 0;
const clock = () => Date.now() + clockOffset;
// A 5 s bubble is too short to inspect here at leisure: 12 s in the preview.
const mascot = useMascot(
  () => state,
  settings,
  () => ({ mode: mode.value }),
  { clock, config: { tipTtlMs: 12_000 } },
);
let runSeq = 0;

function enterMap() {
  runSeq += 1;
  Object.assign(state, {
    location: 'map',
    runs: [...state.runs, { number: runSeq }],
    current: { active: true, number: runSeq, started_at: `run-${runSeq}`, entries: 1, stale_entries: [], incomplete: false },
  });
}
function reenter() {
  if (!state.current) enterMap();
  state.current = { ...state.current, entries: state.current.entries + 1 };
}
function staleBase() {
  if (!state.current) enterMap();
  state.current = { ...state.current, stale_entries: [...state.current.stale_entries, state.current.entries] };
}
function unread() {
  if (!state.current) enterMap();
  state.current = { ...state.current, incomplete: true };
}
function newSession() {
  const id = state.session_info.id + 1;
  Object.assign(state, { runs: [], current: null, location: 'hideout', session_info: { id, name: `Sessão ${id}` } });
}
function endMap(outcome) {
  if (!state.current) enterMap();
  const key = state.current.started_at;
  Object.assign(state, { location: 'hideout' });
  mascot.reportMapResult(key, outcome);
}
// Reactions without speech: the inventory capture on returning to the Hideout.
let captureSeq = 0;
function capture(phase, extra = {}, profit = null) {
  if (!state.current) enterMap();
  captureSeq += 1;
  if (profit != null) state.current = { ...state.current, profit_divine: profit };
  Object.assign(state, { location: 'hideout', capture: { phase, at: `leitura-${captureSeq}`, ...extra } });
}
const toggleMotion = () => (appSettings.value.motion = appSettings.value.motion === 'reduced' ? 'full' : 'reduced');
// Skip the gap between lines (10 min) to see the next one without waiting.
function skipTime() {
  clockOffset += DEFAULT_CONFIG.minGapMs;
  mascot.close();
}
const button = 'h-7 px-2.5 rounded-md text-[12px] bg-white/[0.06] ring-1 ring-white/10 text-slate-200 hover:bg-white/10';
</script>

<template>
  <main class="mx-auto max-w-[1100px] p-6 flex flex-col gap-8 text-slate-200">
    <header>
      <h1 class="text-[18px] font-semibold text-slate-100">Mascote das dicas · pré-visualização</h1>
      <p class="text-[12px] text-slate-400">
        {{ MASCOT_NAME }}: arte em <code>src/assets/mascot/</code>, falas em <code>src/i18n/pt-BR/mascot.js</code>. Balão
        {{ DEFAULT_CONFIG.tipTtlMs / 1000 }} s, {{ DEFAULT_CONFIG.minGapMs / 1000 }} s entre falas, dorme em {{ DEFAULT_CONFIG.sleepSeconds / 60 }} min.
      </p>
    </header>

    <section class="flex flex-col gap-3" data-shot="guide">
      <h2 class="label">Guia da primeira sessão (alvos falsos; ?guide=1&amp;guideStep=N abre num passo)</h2>
      <div class="rounded-xl p-3 ring-1 ring-white/10 bg-ink flex flex-col gap-3">
        <div class="flex items-center gap-2">
          <select data-guide="session" class="h-8 rounded-lg bg-black/30 px-2 text-[13px]">
            <option>Sessão 1 · ativa</option>
          </select>
          <button data-guide="strategies" :class="button">Estratégias</button>
          <button data-guide="overlay" :class="button">Mostrar overlay</button>
          <button data-guide="settings" :class="button">Configurações</button>
          <button :class="button" class="ml-auto" @click="replayGuide">Rever o guia</button>
        </div>
        <div class="grid grid-cols-2 gap-3">
          <div class="h-28 rounded-lg ring-1 ring-white/10 p-2 text-[12px]">Mapas · <span data-guide="cost-header">Custo</span></div>
          <div data-guide="loot" class="h-28 rounded-lg ring-1 ring-white/10 p-2 text-[12px]">Loot do mapa</div>
        </div>
      </div>
      <MascotGuide location="hideout" :session-id="state.session_info.id" />
    </section>

    <section class="flex flex-col gap-3" data-shot="poses">
      <h2 class="label">Poses em 48 px (overlay) e 72 px (destaque)</h2>
      <div class="grid grid-cols-1 gap-4">
        <div v-for="[name, ground] in GROUNDS" :key="name" class="rounded-xl p-3" :style="{ background: ground }">
          <div class="rounded-lg p-3 ring-1 ring-white/10" :style="{ background: overlayBg }">
            <div class="text-[11px] text-slate-300 mb-2">{{ name }}</div>
            <div class="grid grid-cols-5 gap-6 justify-items-center">
              <div v-for="pose in MASCOT_POSES" :key="pose" class="flex flex-col items-center gap-1">
                <div class="flex items-end gap-2 h-[76px]">
                  <Mascot v-for="scale in SCALES" :key="scale" :pose="pose" :scale="scale" />
                </div>
                <span class="text-[11px] text-slate-400">{{ POSE_NAME[pose] }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section class="flex flex-col gap-3" data-shot="gestures">
      <h2 class="label">Gestos (frames.json) · sozinho: micro a cada 4–10 s e ocioso a cada 20–45 s</h2>
      <div class="flex items-center gap-4 rounded-xl p-3" :style="{ background: overlayBg }">
        <Mascot ref="gestureCat" :pose="gesturePose" :scale="3" :cue="gestureCue" />
        <div class="flex flex-wrap gap-1.5">
          <button v-for="(gesture, name) in GESTURES" :key="name" :class="button" @click="playGesture(name)">
            {{ name }} <span class="text-slate-500">· {{ gesture.kind }}</span>
          </button>
        </div>
      </div>
    </section>

    <section class="flex flex-col gap-3" data-shot="tips">
      <h2 class="label">Balões por tipo de dica</h2>
      <div class="grid grid-cols-2 gap-3 rounded-xl p-3" style="background: #141414">
        <div
          v-for="kind in TIP_KINDS"
          :key="kind"
          class="flex items-start gap-1.5 rounded-lg p-2 ring-1 ring-white/10"
          :style="{ background: overlayBg, fontSize: '16px' }"
        >
          <Mascot :pose="TIP_POSES[kind]" />
          <div class="flex-1 min-w-0">
            <div class="text-[11px] text-slate-400 mb-1">{{ t(TIP_LABEL_KEYS[kind]) }} · pose {{ TIP_POSES[kind] }}</div>
            <MascotTip :tip="sample(kind)" />
          </div>
        </div>
      </div>
    </section>

    <section class="flex flex-col gap-3" data-shot="modes">
      <h2 class="label">Onde entra em cada modo (esboço; dados reais ficam onde estão)</h2>
      <div class="flex items-start gap-5 rounded-xl p-4" style="background: #141414">
        <!-- Extended: its own row between the session grid and loot (in place of the loot tip). -->
        <div class="w-[340px] rounded-xl ring-1 ring-white/10 overflow-hidden text-[16px]" :style="{ background: overlayBg }">
          <div class="h-[2em] px-2 flex items-center border-b border-white/[0.06] text-[13px] font-semibold">
            TrueDiv <span class="ml-2 text-[11px] font-normal text-slate-300">No mapa</span>
          </div>
          <div class="px-3 pt-2.5 pb-1.5 text-[1.6em] font-semibold text-emerald-300">+1.24</div>
          <div class="px-3 py-1 text-[12px]">Ice Cave · T15 juicado · custo 0.31</div>
          <div class="h-11 mx-0 border-y border-white/[0.06] bg-white/[0.02] grid grid-cols-4 text-[11px] text-slate-400">
            <span class="p-2">LUCRO</span><span class="p-2">DIV/H MAPAS</span><span class="p-2">COM HIDEOUT</span><span class="p-2">MAPAS</span>
          </div>
          <div class="flex items-start gap-1.5 px-2 pt-1.5">
            <Mascot pose="tip" />
            <MascotTip class="flex-1 mt-0.5" :tip="sample('multi-entry')" />
          </div>
          <div class="mt-1.5 border-t border-white/[0.06] px-3 py-2 text-[11px] text-slate-400">LOOT · MAPAS (lista desce, não é tapada)</div>
          <div class="px-3 pb-2 text-[12px] text-slate-300">
            <div>Exalted Orb ×3 …</div>
            <div>Divine Orb ×1 …</div>
          </div>
        </div>
        <!-- Compact: shown only with a tip, in a row below the grid. -->
        <div class="w-[340px] rounded-xl ring-1 ring-white/10 overflow-hidden text-[16px]" :style="{ background: overlayBg }">
          <div class="h-[2em] px-2 flex items-center border-b border-white/[0.06] text-[13px] font-semibold">
            TrueDiv <span class="ml-2 text-[11px] font-normal text-slate-300">No Hideout</span>
          </div>
          <div class="px-3 pt-2.5 pb-1.5 text-[1.6em] font-semibold text-emerald-300">+0.85</div>
          <div class="h-11 border-y border-white/[0.06] bg-white/[0.02] grid grid-cols-4 text-[11px] text-slate-400">
            <span class="p-2">LUCRO</span><span class="p-2">DIV/H MAPAS</span><span class="p-2">COM HIDEOUT</span><span class="p-2">MAPAS</span>
          </div>
          <div class="flex items-start gap-1.5 px-2 py-1.5">
            <Mascot pose="alert" />
            <MascotTip class="flex-1 mt-0.5" :tip="sample('stale-baseline')" />
          </div>
        </div>
        <!-- Minimal: below the bar, like the reveal. Only warnings and new-session notices. -->
        <div class="w-[302px] text-[16px]">
          <div class="h-8 rounded-xl ring-1 ring-white/10 px-3 flex items-center gap-3 text-[13px]" :style="{ background: overlayBg }">
            <span class="font-semibold text-emerald-300">+1.24</span><span class="text-slate-300">12:03</span><span class="text-slate-300">+6.1/h</span>
          </div>
          <div class="mt-1 flex items-start gap-1.5 rounded-xl px-2 py-1.5 ring-1 ring-white/10" :style="{ background: overlayBg }">
            <Mascot pose="alert" />
            <MascotTip class="flex-1 mt-0.5" :tip="sample('inventory-unread')" />
          </div>
        </div>
      </div>
    </section>

    <section class="flex flex-col gap-3" data-shot="simulator">
      <h2 class="label">Simulador (lógica real de prioridade e frequência)</h2>
      <div class="flex flex-wrap gap-2">
        <button :class="button" @click="enterMap">Entrar em mapa novo</button>
        <button :class="button" @click="reenter">Voltar ao mesmo mapa</button>
        <button :class="button" @click="staleBase">Base velha</button>
        <button :class="button" @click="unread">Inventário não lido</button>
        <button :class="button" @click="newSession">Sessão nova</button>
        <button :class="button" @click="endMap('jackpot')">Fim do mapa: jackpot</button>
        <button :class="button" @click="endMap('loss')">Fim do mapa: prejuízo</button>
        <button :class="button" @click="skipTime">Pular 10 min</button>
        <button :class="button" @click="capture('reading')">Lendo a volta</button>
        <button :class="button" @click="capture('done', { gained: 3 }, 0.4)">Volta lida com lucro</button>
        <button :class="button" @click="capture('failed', { reason: 'grid_timeout' })">Volta não lida</button>
        <button :class="button" @click="capture('pending', { reason: 'blank_cells' })">Base incompleta</button>
        <button :class="button" @click="toggleMotion">Movimento: {{ appSettings.motion === 'reduced' ? 'reduzido' : 'completo' }}</button>
        <span class="self-center text-[12px] text-slate-300">{{ state.location === 'map' ? 'No mapa (só a pose)' : 'No Hideout' }}</span>
        <select v-model="mode" class="h-7 rounded-md bg-white/[0.06] px-2 text-[12px] ring-1 ring-white/10">
          <option value="extended">Estendido</option>
          <option value="compact">Compacto</option>
          <option value="minimal">Mínimo</option>
        </select>
      </div>
      <div class="flex items-start gap-6">
        <div class="w-[340px] flex items-start gap-1.5 rounded-xl p-2 ring-1 ring-white/10 min-h-16" :style="{ background: overlayBg, fontSize: '16px' }">
          <template v-if="mascotVisible(settings, state.session_info?.id)">
            <Mascot :pose="mascot.pose.value" :cue="mascot.cue.value" :talking="Boolean(mascot.tip.value?.text)" :calm="state.location === 'map'" />
            <MascotTip
              class="flex-1 mt-0.5"
              :tip="mascot.tip.value"
              @close="mascot.close()"
              @mute="mascot.mute($event)"
              @silence="mascot.silence()"
              @hold="mascot.hold($event)"
            />
          </template>
          <span v-else class="text-[12px] text-slate-400 p-1">Mascote escondido.</span>
        </div>
        <div class="w-[300px] rounded-xl bg-ink p-3 ring-1 ring-white/10 text-[13px]">
          <MascotSettings v-model="settings" :session-id="state.session_info?.id" />
        </div>
      </div>
    </section>
  </main>
</template>

<style>
/* The app's style.css prevents scrolling (overlay window). The page scrolls here. */
html:has(body.preview),
body.preview,
body.preview #app {
  overflow: auto;
  height: auto;
  min-height: 100%;
  background: #0c1018;
  user-select: text;
}
</style>
