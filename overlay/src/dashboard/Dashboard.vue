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
// The app's motion toggle (Settings › Overlay, shared through localStorage) also applies here.
const uiSettings = useSettings();
bindUiSound(uiSettings);
const reducedMotion = computed(() => uiSettings.value.motion === 'reduced');
const live = reactive(initialLive());
const sessions = useSessions(api, live);
// Refs at the top for the template: selected session, list, and whether the selection is active.
const { choice: sessionChoice, list: sessionList, isActive: sessionActive, others: otherSessions } = sessions;
const sessionCommand = (cmd, extra) => api.command(cmd, extra);
// Drops (F6) uses the same period as Statistics.
const drops = useMapDrops(api);
const { view, mapsRange, statsRange, range } = useDashboardRanges();
watch(view, (value) => {
  if (value !== 'maps') detail.value = null; // Loot disappears in these views, and the item panel would disappear with it.
  if (value === 'stats') sessions.requestStats();
});
// Drops and statistics always cover one league (W7): the current league or the one chosen in the league tabs.
const dropsKey = computed(() => (view.value === 'drops' ? `${sessions.scope.value}|${statsRange.value}|${sessions.leagueAsked.value ?? ''}` : null));
watch(dropsKey, (key) => key && drops.request(sessions.scope.value, statsRange.value, { league: sessions.leagueAsked.value }), { immediate: true });
const pauseHideout = computed(() => !!live.stats?.pause_hideout);
// Statistics for the selected session and period. Null until the engine sends them.
const period = computed(() => sessions.periods.value?.[statsRange.value] ?? null);
// Marked jackpots in history: those in the period shown by Maps.
const jackpots = computed(() => jackpotMoments(sessions.periods.value?.[mapsRange.value]));
// Session time and Div/h including Hideout: only the entire active session has these live numbers.
const wholeActive = computed(() => sessions.isActive.value && mapsRange.value === 'all');
// Below 1100 px: compact cards and a history without the Entries and Deaths columns.
const COMPACT = window.matchMedia('(max-width: 1099px)');
const compact = ref(COMPACT.matches);
const onCompact = (event) => (compact.value = event.matches);
// Engine responses that only become data on screen (catalogs, review, receipt, backups...).
const { catalog, labelCatalog, runCheck, captureHealth, dataInfo, receipt, exported, exporting, voteResult, priceResult, backups, ...replies } =
  useEngineReplies(api);
const openNoticeRun = (run, action) => openNoticeRunIn(run, action, { view, sessions, mapsRange, selected });
const showCosts = ref(false);
const profileSaveReply = ref(null);
const notice = ref(null);
const footerEvent = ref(null);
let noticeTimer = null;
let restoredPending = false; // Database restored: reload everything on the first state from the new engine.
const detail = ref(null);
const showSettings = ref(false);
const settingsSection = ref('visual');
const gear = ref(null);
// Wide window: the item panel pushes the main area aside. Narrow: it overlays it with a dark backdrop.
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
// Block clicks until the engine responds: delete strategy, start session, back up and restore the database.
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

// One map: its rows. Multiple maps: sum by item, each part at its map's price (quotes.js).
const lootItems = computed(() => (selectedRun.value ? selectedRun.value.loot || [] : mergeLoot(runs.value)));
// The open item tracks the loot (value and votes change). If it disappears from the list, keep its last snapshot.
const detailItem = computed(() => (detail.value ? lootItems.value.find((item) => item.id === detail.value.id) || detail.value : null));
// Opening an item (a different one or the same one again) does not show the result of a previous submission.
function openDetail(item) {
  showSettings.value = false;
  voteResult.value = null;
  detail.value = item;
}
function openSettings(section = 'visual') {
  if (!showSettings.value) playUiSound('open');
  detail.value = null;
  settingsSection.value = section;
  showSettings.value = true;
  sessions.refresh(); // Each session's maps and profit change during play.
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
// Current league (W7): selector, confirmation, and the note on the map list that combines leagues.
const { show: showLeague, choose: chooseLeague, confirm: confirmLeague, note: mixedNote } = useLeagueView(api, live, sessions, runs);
// The top banner already asks for the league. The startup check skips that line (one fewer banner at the top).
const leagueInBanner = computed(() => leagueWarnings(live.league).length > 0);
const setPriceSource = (value) => api.command('price_source', { value });
const setPauseHideout = (on) => api.command('set_pause_hideout', { on });
function refreshPrices() {
  priceResult.value = null;
  api.command('refresh_prices');
}
// New session: the screen shows the active (empty) session. Previous sessions stay in the selector.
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

// L16: a stopped, silent, or logless engine is shown in place of stale numbers.
const requestDrops = () => dropsKey.value && drops.request(sessions.scope.value, statsRange.value, { keep: true, league: sessions.leagueAsked.value });
const engine = useEngineHealth(live, {
  onRecovered: () => {
    locks.reset();
    askAgain({ api, history, sessions, requestDrops, settings: showSettings.value ? { reset: () => (backups.value = null) } : null });
  },
});
provide(ENGINE_WAIT, (loading) => waitText(engine.status.value, loading));
const backupUnavailable = computed(() => {
  const { status, dbWait } = engine.status.value;
  return status === 'stopped' || dbWait ? engine.problem.value?.detail : null;
});
const restarting = ref(false);
function retryEngine() {
  restarting.value = true;
  api.restartEngine?.();
  setTimeout(() => (restarting.value = false), 3000);
}
const checkBlocking = ref(false);
// Client.txt step visible: Breu's guide waits even if already in progress (it resumes once the log issue is solved).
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

// New map, closed map, or map with loot in the active session: the database history changes with it.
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
  // Cached prices for tablets and waystones (expanded catalog) for cost per use (N2).
  if (!labelCatalog.value.length) api.command('catalog', { scope: 'label' });
}
const saveProfile = (payload) => api.command('profile_save', payload);
const activateProfile = (id) => api.command('profile_activate', { id });

onMounted(() => {
  WIDE.addEventListener('change', onWide);
  COMPACT.addEventListener('change', onCompact);
  api.onEngine((message) => {
    if (message.cell_request_id && (message.type === 'notice' || message.type === 'error')) cellReply.value = message;
    if (message.profile_request_id && (message.code === 'engine.cost.profile_saved' || message.type === 'error')) profileSaveReply.value = message;
    engine.onMessage(message);
    locks.onMessage(message);
    if (unreadable.onMessage(message)) return;
    if (sessions.onMessage(message) || drops.onMessage(message) || replies.onMessage(message)) return;
    if (message.type === 'state') {
      trackGuideSession(uiSettings.value, message);
      Object.assign(live, message, { alive: true });
      if (Object.hasOwn(message, 'message') || typeof message.code === 'string') footerEvent.value = message;
      if (restoredPending) {
        // First state from the new engine with the restored database: reload history, sessions, and statistics.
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
      // The engine restarts with the restored database. The notice stays in the footer and Settings closes.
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
    <!-- Capture failure, pending return, and stale baseline: full-width banner with the reason and what to do. -->
    <CaptureStatus class="shrink-0" :capture="live.capture" :stale="captureStale" variant="banner" />
    <!-- Current league without player confirmation, or session with maps from more than one league. -->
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
        // M7 (UI abuse QA): at low height (150%, minimum window size, Client.txt card) the area scrolls instead of squeezing the tables.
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
      <!-- Full name of the current league, always visible (the header only has room for the button). -->
      <LeagueChip variant="line" :league="live.league" @open="showLeague = true" />
    </footer>

    <DashboardMascot :location="live.location" :session-id="live.session_info?.id" />
    <!-- One question at a time on startup (session startup case 4): Breu's guide waits for the session prompt, the receipt, the continued
         session notice, startup check problems (W6), and a permanently stopped engine (the speech bubble would cover the message). -->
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
        :initial-section="settingsSection"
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
        :backup-unavailable="backupUnavailable"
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
      :save-reply="profileSaveReply"
      @close="showCosts = false"
      @save="saveProfile"
      :deleting="locks.busy.profile"
      @delete="locks.deleteProfile"
      @activate="activateProfile"
      @tablet-new="api.command('tablet_new', $event)"
    />
  </div>
</template>
