<script setup>
import { t } from '../i18n/index.js';

import { computed, onBeforeUnmount, onMounted, provide, reactive, ref, watch } from 'vue';
import CaptureStatus from '../components/CaptureStatus.vue';
import CostProfiles from './CostProfiles.vue';
import DashboardMascot from './DashboardMascot.vue';
import MascotGuide from './MascotGuide.vue';
import { trackGuideSession } from '../mascot-guide.js';
import { guideSessionReady } from '../mascot-visibility.js';
import ItemDetail from './ItemDetail.vue';
import LeagueBanner from './LeagueBanner.vue';
import LeagueChip from './LeagueChip.vue';
import LeagueDialog from './LeagueDialog.vue';
import LeagueTabs from './LeagueTabs.vue';
import MapDrops from './MapDrops.vue';
import SettingsModal from './SettingsModal.vue';
import StartupCheck from './StartupCheck.vue';
import { useEngineHealth } from '../useEngineHealth.js';
import { ENGINE_WAIT, LABELS, engineMessageText, footerText, guideAllowed, problemText, trackingStatus, waitText } from '../engineTexts.js';
import { askAgain } from './engineRecovered.js';
import StatsView from './StatsView.vue';
import SessionPrompt from './SessionPrompt.vue';
import SessionReceipt from './SessionReceipt.vue';
import UndoToast from './UndoToast.vue';
import { useLootUndo } from './useLootUndo.js';
import { ALL_SESSIONS, useSessions } from './sessions.js';
import { jackpotMoments } from './stats.js';
import { useMapDrops } from './mapDrops.js';
import { useLeagueView } from './leagueView.js';
import { leagueWarnings } from '../league.js';
import { mergeLoot } from '../quotes.js';
import { useSettings } from '../settings.js';
import DashboardHeader from './DashboardHeader.vue';
import DashboardCloseDialog from './DashboardCloseDialog.vue';
import MapsView from './MapsView.vue';
import { initialLive } from './liveState.js';
import { watchResumedSession } from './resumedNotice.js';
import { ranges, useDashboardRanges } from './dashboardRanges.js';
import { openNoticeRun as openNoticeRunIn } from './noticeRun.js';
import { clock, useRunHistory } from './useRunHistory.js';
import { useEngineReplies } from './useEngineReplies.js';
import { useActionLocks } from './useActionLocks.js';
import UnreadableRuns from './UnreadableRuns.vue';
import { SHOW_UNREADABLE, useUnreadableRuns } from './unreadableRuns.js';
import { CELL_REPLY } from './cellReview.js';
import { bindUiSound, playUiSound } from '../uiSounds.js';
import './motion.css';

const api = window.truediv;
const cellReply = ref(null);
provide(CELL_REPLY, cellReply);
// Chave de movimento do app (Configurações › Overlay, compartilhada pelo localStorage): vale também aqui.
const uiSettings = useSettings();
bindUiSound(uiSettings);
const reducedMotion = computed(() => uiSettings.value.motion === 'reduced');
const live = reactive(initialLive());
const sessions = useSessions(api, live);
// Refs no topo para o template: sessão escolhida, lista e se é a ativa.
const { choice: sessionChoice, list: sessionList, isActive: sessionActive, others: otherSessions } = sessions;
const sessionCommand = (cmd, extra) => api.command(cmd, extra);
// Drops (F6) usa o mesmo período das Estatísticas.
const drops = useMapDrops(api);
const { view, mapsRange, statsRange, range } = useDashboardRanges();
watch(view, (value) => {
  if (value !== 'maps') detail.value = null; // o loot some nessas vistas; o painel do item iria junto
  if (value === 'stats') sessions.requestStats();
});
// Drops e estatísticas são sempre de uma liga só (W7): a em uso ou a escolhida nas abas de liga.
const dropsKey = computed(() => (view.value === 'drops' ? `${sessions.scope.value}|${statsRange.value}|${sessions.leagueAsked.value ?? ''}` : null));
watch(dropsKey, (key) => key && drops.request(sessions.scope.value, statsRange.value, { league: sessions.leagueAsked.value }), { immediate: true });
const pauseHideout = computed(() => !!live.stats?.pause_hideout);
// Estatísticas da sessão escolhida no período escolhido; null até o motor mandar.
const period = computed(() => sessions.periods.value?.[statsRange.value] ?? null);
// Jackpots marcados no histórico: os do período que a vista Mapas mostra.
const jackpots = computed(() => jackpotMoments(sessions.periods.value?.[mapsRange.value]));
// Tempo de sessão e Div/h com Hideout: só a sessão ativa inteira tem esses números ao vivo.
const wholeActive = computed(() => sessions.isActive.value && mapsRange.value === 'all');
// Abaixo de 1100 px: cards compactos e histórico sem as colunas Entradas e Mortes.
const COMPACT = window.matchMedia('(max-width: 1099px)');
const compact = ref(COMPACT.matches);
const onCompact = (event) => (compact.value = event.matches);
// Respostas do motor que só viram dado na tela (catálogos, conferência, recibo, cópias...).
const { catalog, labelCatalog, runCheck, captureHealth, dataInfo, receipt, exported, exporting, voteResult, priceResult, backups, ...replies } =
  useEngineReplies(api);
const openNoticeRun = (run, action) => openNoticeRunIn(run, action, { view, sessions, mapsRange, selected });
const showCosts = ref(false);
const notice = ref(null);
const footerEvent = ref(null);
let noticeTimer = null;
let restoredPending = false; // banco restaurado: recarrega tudo no primeiro estado do motor novo
const detail = ref(null);
const showSettings = ref(false);
const gear = ref(null);
// Janela larga: o painel do item empurra a área principal; estreita: sobrepõe com fundo escuro.
const WIDE = window.matchMedia('(min-width: 1440px)');
const wide = ref(WIDE.matches);
const onWide = (event) => (wide.value = event.matches);

const history = useRunHistory(api, live, sessions, mapsRange, wholeActive);
const { selected, runs, selectedRun, load, onHistory } = history;
const unreadable = useUnreadableRuns(api, () => {
  load({ keepSelection: true });
  sessions.refresh();
  sessions.requestStats();
  requestDrops();
  if (receipt.value) api.command('session_receipt', { session: receipt.value.session.id });
});
provide(SHOW_UNREADABLE, (scope = { session: sessions.scope.value, range: mapsRange.value }) => unreadable.open(scope));
// Travas de clique até a resposta do motor: excluir estratégia, começar sessão, cópia e restauração do banco.
const locks = useActionLocks({ api, flash, ask: (text) => confirm(text), current: () => live.session_info?.id });
const {
  notice: undoNotice,
  backlog: undoBacklog,
  focus: focusLoot,
  notDrop,
  restore: restoreLoot,
  undo,
  push: pushNotice,
  clear: clearUndo,
} = useLootUndo({
  api,
  run: () => selectedRun.value,
  onExclude: (item) => detail.value?.id === item.id && (detail.value = null),
  newSession: () => locks.newSession({ confirmed: true }),
});
watchResumedSession(live, undoNotice);
const captureStale = computed(() => Boolean(live.current?.stale_entries?.length));

// Um mapa: as linhas dele. Vários: a soma por item, cada parte com a cotação do seu mapa (quotes.js).
const lootItems = computed(() => (selectedRun.value ? selectedRun.value.loot || [] : mergeLoot(runs.value)));
// O item aberto acompanha o loot (valor e votos mudam); se sumir da lista, fica a última foto.
const detailItem = computed(() => (detail.value ? lootItems.value.find((item) => item.id === detail.value.id) || detail.value : null));
// Abrir um item (outro ou o mesmo de novo) não mostra o resultado de um envio anterior.
function openDetail(item) {
  showSettings.value = false;
  voteResult.value = null;
  detail.value = item;
}
function openSettings() {
  if (!showSettings.value) playUiSound('open');
  detail.value = null;
  showSettings.value = true;
  sessions.refresh(); // mapas e lucro de cada sessão mudam enquanto se joga
  backups.value = null;
  api.command('backups');
}
function closeSettings() {
  if (showSettings.value) playUiSound('close');
  showSettings.value = false;
}
function onCaptureClick(event) {
  if (event.target?.closest?.('[role="tab"]')) playUiSound('tab');
}
// Liga em uso (W7): seletor, confirmação e a nota da lista de mapas que junta ligas.
const { show: showLeague, choose: chooseLeague, confirm: confirmLeague, note: mixedNote } = useLeagueView(api, live, sessions, runs);
// A faixa de cima já pede a liga: a verificação ao abrir não repete a mesma linha (uma faixa a menos no topo).
const leagueInBanner = computed(() => leagueWarnings(live.league).length > 0);
const setPriceSource = (value) => api.command('price_source', { value });
const setPauseHideout = (on) => api.command('set_pause_hideout', { on });
function refreshPrices() {
  priceResult.value = null;
  api.command('refresh_prices');
}
// Sessão nova: a tela passa a mostrar a sessão ativa (vazia); as anteriores ficam no seletor.
function newSession() {
  if (!locks.newSession()) return;
  showSettings.value = false;
  view.value = 'maps';
  sessions.choice.value = 'active';
  mapsRange.value = 'all';
}
const answerPrompt = (choice, remember) => api.command('session_open_choice', { choice, remember });
function suggestPrice(vote) {
  voteResult.value = null;
  api.command('suggest_price', vote);
}
const lootTitle = computed(() => {
  const run = selectedRun.value;
  if (run) return `${run.name} · ${clock(run.started_at)}${run.entries > 1 ? t('dashboard.entriesSameMap', { entries: run.entries }) : ''}`;
  const label = ranges().find(([key]) => key === mapsRange.value)[1];
  return sessions.scope.value === ALL_SESSIONS ? t('dashboard.allSessions', { label }) : label;
});

// L16: motor parado, mudo ou sem log aparece no lugar dos números velhos.
const requestDrops = () => dropsKey.value && drops.request(sessions.scope.value, statsRange.value, { keep: true, league: sessions.leagueAsked.value });
const engine = useEngineHealth(live, {
  onRecovered: () => {
    locks.reset();
    askAgain({ api, history, sessions, requestDrops, settings: showSettings.value ? { reset: () => (backups.value = null) } : null });
  },
});
provide(ENGINE_WAIT, (loading) => waitText(engine.status.value, loading));
const restarting = ref(false);
function retryEngine() {
  restarting.value = true;
  api.restartEngine?.();
  setTimeout(() => (restarting.value = false), 3000);
}
const checkBlocking = ref(false);
// Passo do Client.txt à vista: o guia do Breu espera mesmo em andamento (continua quando o log se resolve).
const logBlocking = ref(false);
const closeRequested = ref(false);
let stopCloseRequests;
function chooseDashboardClose(choice) {
  if (!closeRequested.value) return;
  closeRequested.value = false;
  api.dashboardCloseChoice(choice);
}

const guideOn = computed(() =>
  guideAllowed({
    prompt: live.session_prompt,
    receipt: receipt.value,
    opening: undoNotice.value?.opening,
    logBlocking: logBlocking.value,
    checkBlocking: checkBlocking.value,
    running: uiSettings.value.guide === 'running',
    state: engine.status.value,
  }),
);
const statusText = computed(() => trackingStatus(live, engine.problem.value));

// Mapa novo, fechado ou com loot na sessão ativa: o histórico do banco muda junto.
const liveSignature = computed(() =>
  live.runs
    .map(
      (run) =>
        `${run.started_at}|${run.entries}|${run.loot_divine}|${run.cost_divine}|${run.loot?.length ?? 0}|${run.incomplete}|${run.unknown_pending ?? 0}|${run.active}|${run.state}`,
    )
    .join(','),
);
watch(liveSignature, () => {
  if (sessions.isActive.value || sessions.scope.value === ALL_SESSIONS) load({ keepSelection: true });
  requestDrops();
});

function flash(value, kind) {
  notice.value = {
    get text() {
      return engineMessageText(value);
    },
    kind,
  };
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => (notice.value = null), 4000);
}
function openCosts() {
  showCosts.value = true;
  if (!catalog.value.length) api.command('catalog');
  // Cotações do cache de tablets e waystones (catálogo ampliado), para o custo por uso (N2).
  if (!labelCatalog.value.length) api.command('catalog', { scope: 'label' });
}
const saveProfile = ({ id, profile }) => api.command('profile_save', { id, profile });
const activateProfile = (id) => api.command('profile_activate', { id });

onMounted(() => {
  WIDE.addEventListener('change', onWide);
  COMPACT.addEventListener('change', onCompact);
  api.onEngine((message) => {
    if (message.cell_request_id && (message.type === 'notice' || message.type === 'error')) cellReply.value = message;
    engine.onMessage(message);
    locks.onMessage(message);
    if (unreadable.onMessage(message)) return;
    if (sessions.onMessage(message) || drops.onMessage(message) || replies.onMessage(message)) return;
    if (message.type === 'state') {
      trackGuideSession(uiSettings.value, message);
      Object.assign(live, message, { alive: true });
      if (Object.hasOwn(message, 'message') || typeof message.code === 'string') footerEvent.value = message;
      if (restoredPending) {
        // Primeiro estado do motor novo, com o banco restaurado: histórico, sessões e estatísticas de novo.
        restoredPending = false;
        load();
        sessions.refresh();
        sessions.requestStats();
      }
    } else if (message.type === 'history') onHistory(message);
    else if (message.type === 'notice' || message.type === 'error') {
      if (message.undo) pushNotice({ event: message, undo: message.undo });
      else if (engineMessageText(message)) flash(message, message.type);
      if (message.type === 'notice') {
        load({ keepSelection: true });
        sessions.requestStats();
        requestDrops();
      }
    } else if (message.type === 'backup_restored') {
      // O motor reinicia com o banco restaurado: o aviso fica no rodapé e as Configurações fecham.
      showSettings.value = false;
      backups.value = null;
      flash(message, 'notice');
      restoredPending = true;
    } else if (message.type === 'zoom') flash(message, 'notice');
    else if (message.type === 'log' && !engine.status.value.dbWait?.matches(message)) footerEvent.value = message;
  });
  stopCloseRequests = api.onDashboardCloseRequested?.((show) => (closeRequested.value = show));
  api.command('state');
  sessions.refresh();
  load();
});
onBeforeUnmount(() => {
  stopCloseRequests?.();
  unreadable.finish();
  WIDE.removeEventListener('change', onWide);
  COMPACT.removeEventListener('change', onCompact);
});
</script>

<template>
  <div
    :class="['dash ds12 relative h-full flex flex-col overflow-x-clip bg-ink text-slate-200', reducedMotion && 'motion-reduced']"
    @click.capture="onCaptureClick"
  >
    <DashboardHeader
      v-model:view="view"
      v-model:session="sessionChoice"
      v-model:range="range"
      :live="live"
      :status-text="statusText"
      :capture-stale="captureStale"
      :compact="compact"
      :show-settings="showSettings"
      :capture-health="captureHealth"
      :other-sessions="otherSessions"
      @costs="openCosts"
      @settings="openSettings"
      @league="showLeague = true"
      @open-run="openNoticeRun"
      @gear="gear = $event"
    />
    <!-- Falha, pendência e base antiga da captura: faixa inteira, com o motivo e o que fazer. -->
    <CaptureStatus class="shrink-0" :capture="live.capture" :stale="captureStale" variant="banner" />
    <!-- Liga em uso sem confirmação do jogador, ou sessão com mapas de mais de uma liga. -->
    <LeagueBanner
      :league="live.league"
      :session-busy="locks.busy.session !== false"
      @confirm="confirmLeague"
      @open="showLeague = true"
      @new-session="newSession"
    />

    <main
      id="view-panel"
      role="tabpanel"
      :aria-labelledby="`view-tab-${view}`"
      :class="[
        // M7 (QA de abuso da interface): com pouca altura (150%, janela mínima, cartão do Client.txt) a área rola, em vez de espremer as tabelas.
        'flex-1 min-h-0 overflow-y-auto flex flex-col gap-4 p-4 transition-[padding] duration-200 motion-reduce:transition-none',
        detailItem && wide && 'pr-[356px]',
      ]"
    >
      <p v-if="engine.problem.value" role="alert" class="px-3 py-2 rounded-lg bg-amber-500/15 text-amber-100 text-[12px]">
        <strong class="font-semibold">{{ engine.problem.value.title }}.</strong>
        {{ problemText(engine.problem.value, engine.status.value) }}
        <template v-if="engine.problem.value.kind === 'stopped' && engine.restartIn.value">
          {{ t('dashboard.retryingS', { restartIn: engine.restartIn.value }) }}</template
        >
        <button
          v-if="engine.problem.value.kind === 'stopped' && engine.gaveUp.value"
          type="button"
          class="ml-2 h-7 px-3 rounded-md bg-amber-300/20 text-amber-50 font-medium hover:bg-amber-300/30 aria-disabled:opacity-50"
          :aria-disabled="restarting"
          @click="!restarting && retryEngine()"
        >
          {{ restarting ? LABELS.retrying : LABELS.retry }}
        </button>
      </p>
      <StartupCheck
        :live="live"
        :league-in-banner="leagueInBanner"
        @open-settings="openSettings"
        @refresh-prices="refreshPrices"
        @blocking="checkBlocking = $event"
        @log-blocking="logBlocking = $event"
      />
      <LeagueTabs
        v-if="view !== 'maps' && live.league"
        :buckets="sessions.leagues.value"
        :shown="sessions.shownLeague.value"
        :in-use="live.league.id ?? null"
        @select="sessions.league.value = $event"
      />
      <StatsView v-if="view === 'stats'" :period="period" />
      <MapDrops
        v-else-if="view === 'drops'"
        :maps="drops.maps.value"
        :outside="drops.outside.value"
        :has-unreadable="drops.unreadable.value > 0"
        @show-unreadable="unreadable.open(drops.unreadableScope.value)"
      />
      <MapsView
        v-else
        v-model:range="mapsRange"
        :live="live"
        :history="history"
        :mixed="mixedNote"
        :pause-hideout="pauseHideout"
        :compact="compact"
        :whole-active="wholeActive"
        :session-active="sessionActive"
        :jackpots="jackpots"
        :run-check="runCheck"
        :label-catalog="labelCatalog"
        :loot-items="lootItems"
        :loot-title="lootTitle"
        :open-id="detailItem?.id ?? null"
        :focus-id="focusLoot"
        :dimmed="!!engine.problem.value"
        :last-error="notice?.kind === 'error' ? notice : null"
        :undo-notice="undoNotice"
        @undo="undo"
        @select="selected = $event"
        @open-detail="openDetail"
        @not-drop="notDrop"
        @restore="restoreLoot"
        @focused="focusLoot = null"
      />
    </main>

    <footer class="flex items-center gap-3 px-4 py-2 border-t border-white/[0.06] text-[11px]">
      <span class="min-w-0 flex-1 truncate">
        <span v-if="notice" :class="notice.kind === 'error' ? 'text-rose-300' : 'text-emerald-300'">{{ notice.text }}</span>
        <span v-else class="text-slate-300">{{ footerText(engine.status.value, footerEvent) }}</span>
      </span>
      <!-- A liga em uso por extenso, sempre à vista (o cabeçalho só tem espaço para o botão). -->
      <LeagueChip variant="line" :league="live.league" @open="showLeague = true" />
    </footer>

    <DashboardMascot :location="live.location" :session-id="live.session_info?.id" />
    <!-- Uma pergunta por vez na abertura (caso 4 de abertura da sessão): o guia do Breu espera a pergunta da sessão, o recibo, o aviso de sessão
         continuada, os problemas da verificação ao abrir (W6) e o motor parado de vez (o balão cobriria a mensagem). -->
    <MascotGuide v-if="guideOn && guideSessionReady(uiSettings, live.session_info?.id)" :location="live.location" :session-id="live.session_info?.id" />
    <DashboardCloseDialog v-if="closeRequested" @shown="api.dashboardCloseShown()" @choose="chooseDashboardClose" />
    <Transition name="t-toast">
      <UndoToast v-if="undoNotice" :notice="undoNotice" :more="undoBacklog.length" @undo="undo" @close="clearUndo" />
    </Transition>

    <Transition name="drawer">
      <ItemDetail v-if="detailItem" :item="detailItem" :pushed="wide" :result="voteResult" @close="detail = null" @suggest="suggestPrice" />
    </Transition>

    <Transition name="modal">
      <SessionReceipt
        v-if="receipt && !live.session_prompt"
        :receipt="receipt"
        :exported="exported"
        :exporting="exporting"
        @close="receipt = null"
        @export="replies.exportCsv"
      />
    </Transition>

    <UnreadableRuns v-if="unreadable.scope.value" :view="unreadable" />

    <Transition name="modal">
      <SessionPrompt
        v-if="live.session_prompt && !showSettings"
        :prompt="live.session_prompt"
        :engine="engine.status.value"
        :restarting="restarting"
        @retry="retryEngine"
        @dismiss="live.session_prompt = null"
        @answer="answerPrompt"
      />
    </Transition>

    <Transition name="modal">
      <LeagueDialog
        v-if="showLeague && live.league"
        :league="live.league"
        :map-open="live.current?.active === true"
        @close="showLeague = false"
        @choose="chooseLeague"
      />
    </Transition>

    <Transition name="settings-dialog">
      <SettingsModal
        v-if="showSettings"
        :price-source="live.price_source"
        :prices="live.prices"
        :price-result="priceResult"
        :pause-hideout="pauseHideout"
        :return-to="gear"
        @close="closeSettings"
        :sessions="sessionList"
        :active-session="live.session_info?.id ?? null"
        :open-mode="live.session_info?.open_mode ?? 'ask'"
        :open-recent="live.session_info?.open_recent ?? 30"
        @new-session="newSession"
        @session="sessionCommand"
        @delete-session="sessions.remove"
        :forget-preview="sessions.forgetPreview.value"
        :delete-error="sessions.deleteError.value"
        @confirm-delete="sessions.confirmRemove"
        @cancel-delete="sessions.cancelRemove"
        @price-source="setPriceSource"
        @refresh-prices="refreshPrices"
        @pause-hideout="setPauseHideout"
        :label-upload="!!live.label_upload"
        :data-info="dataInfo"
        @label-upload="api.command('label_upload_set', { on: $event })"
        :backups="backups"
        :backup-busy="locks.busy.backup"
        :backup-feedback="locks.copyFeedback.value"
        :backup-restoring="locks.restoring.value"
        :session-busy="locks.busy.session !== false"
        @backup="locks.backup"
        :inventory-key="live.health?.inventory_key ?? null"
        :default-inventory-key="live.health?.default_inventory_key ?? 'I'"
        @inventory-key="api.command('inventory_key_set', $event)"
      />
    </Transition>

    <CostProfiles
      v-if="showCosts"
      :profiles="live.profiles"
      :active="live.active_profile"
      :catalog="catalog"
      :cache-catalog="labelCatalog"
      :exalted-per-divine="live.exalted_per_divine"
      @close="showCosts = false"
      @save="saveProfile"
      :deleting="locks.busy.profile"
      @delete="locks.deleteProfile"
      @activate="activateProfile"
      @tablet-new="api.command('tablet_new', $event)"
    />
  </div>
</template>
