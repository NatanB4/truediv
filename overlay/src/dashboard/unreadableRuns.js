import { t } from '../i18n/index.js';
import ptBR from '../i18n/pt-BR/engine.js';
import { computed, ref } from 'vue';

const LIST = 'unreadable_runs';
const PREVIEW = 'unreadable_preview';
const REPAIR = 'unreadable_repair';
const DELETE = 'unreadable_delete';
const EXPECTED_ERRORS = new Set([
  'engine.command.period_invalid',
  'engine.run.delete_confirm',
  'engine.run.invalid',
  'engine.run.no_longer_unreadable',
  'engine.run.repair_mismatch',
  'engine.run.action_invalid',
  'engine.command.number_out_of_range',
  'engine.command.db_busy',
]);
// Compatibility with responses predating the code field.
const legacyErrors = new Map([...EXPECTED_ERRORS].map((code) => [ptBR[code], code]));
export const SHOW_UNREADABLE = Symbol('showUnreadable');
export const unreadableLabel = () => t('dashboard.maps.unreadable.viewUnreadableMaps');

const REASONS = {
  get incomplete_record() {
    return t('dashboard.maps.incompleteRecord');
  },
  get loot_mismatch() {
    return t('dashboard.maps.unreadable.savedTotalDiffersSumMapS');
  },
  get negative_duration() {
    return t('dashboard.maps.unreadable.savedDurationNegative');
  },
  get invalid_price() {
    return t('dashboard.maps.unreadable.itemInvalidPriceQuantity');
  },
  get invalid_loot() {
    return t('dashboard.maps.unreadable.savedListItemsDamaged');
  },
  get invalid_date() {
    return t('dashboard.maps.unreadable.startEndDateUnreadable');
  },
  get invalid_number() {
    return t('dashboard.maps.unreadable.mapRecordContainsInvalidNumber');
  },
  get invalid_cost_or_quotes() {
    return t('dashboard.maps.unreadable.entryCostPricesUnreadable');
  },
  get invalid_exclusions() {
    return t('dashboard.maps.unreadable.listItemsMarkedDropUnreadable');
  },
};

export const unreadableReason = (reason) => REASONS[reason] ?? t('dashboard.maps.unreadable.fieldMapRecordUnreadable');

export function useUnreadableRuns(api, changed = () => {}) {
  const scope = ref(null);
  const runs = ref(null);
  const confirmation = ref(null);
  const busy = ref(null);
  const feedbackKey = ref(null);
  const feedback = computed(() => (feedbackKey.value ? t(feedbackKey.value) : ''));
  const pendingKey = ref(null);
  let timer;

  function finish() {
    clearTimeout(timer);
    busy.value = pendingKey.value = null;
  }

  function send(cmd, fields) {
    busy.value = cmd;
    pendingKey.value = fields.key ?? null;
    api.command(cmd, fields);
    timer = setTimeout(() => {
      finish();
      confirmation.value = null;
      runs.value = null;
      feedbackKey.value =
        cmd === DELETE || cmd === REPAIR
          ? 'dashboard.maps.unreadable.engineHasnTConfirmedResultYet'
          : 'dashboard.maps.unreadable.engineTookTooLongRespondRefresh';
    }, 12000);
    timer.unref?.();
  }

  function refresh() {
    if (!scope.value || busy.value) return;
    runs.value = confirmation.value = null;
    send(LIST, { ...scope.value });
  }

  function open(selection = {}) {
    if (!selection || busy.value) return;
    const { session, range = 'all', league } = selection;
    scope.value = { ...(session == null ? {} : { session }), range, ...(league == null ? {} : { league }) };
    feedbackKey.value = null;
    refresh();
  }

  function close() {
    if (busy.value === DELETE || busy.value === REPAIR) return;
    finish();
    scope.value = confirmation.value = null;
  }

  function preview(run) {
    if (busy.value || !runs.value?.some(({ key }) => key === run.key)) return;
    feedbackKey.value = null;
    confirmation.value = { run };
    send(PREVIEW, { key: run.key });
  }

  function remove() {
    if (busy.value || confirmation.value?.maps !== 1) return;
    send(DELETE, { key: confirmation.value.run.key, confirm: true, maps: confirmation.value.maps });
  }

  function repair(run) {
    if (busy.value || !runs.value?.some(({ key, can_repair }) => key === run.key && can_repair)) return;
    feedbackKey.value = null;
    confirmation.value = null;
    send(REPAIR, { key: run.key });
  }

  function onMessage(message) {
    const cmd = busy.value;
    if ((message.type === REPAIR || message.type === DELETE) && message.type !== cmd) {
      // The engine may finish after the UI timeout expires.
      changed();
      return true;
    }
    if (!cmd) return false;
    if (message.type === 'error' && (message.undelivered ?? message.cmd) === cmd) {
      finish();
      confirmation.value = null;
      runs.value = null;
      const code = message.code ?? legacyErrors.get(message.message);
      feedbackKey.value = EXPECTED_ERRORS.has(code)
        ? code
        : cmd === DELETE || cmd === REPAIR
          ? 'dashboard.maps.unreadable.couldConfirmChangeRefreshListCheck'
          : 'dashboard.maps.unreadable.couldLoadUnreadableMapsTryRefreshing';
      return true;
    }
    if (message.type !== cmd) return false;
    if (cmd === LIST) {
      const { range, session, league } = scope.value;
      if (message.range !== range || (session !== undefined && message.session !== session) || message.league !== league) return false;
      runs.value = message.runs;
      finish();
    } else if (message.key === pendingKey.value) {
      finish();
      if (cmd === PREVIEW && message.maps === 1) confirmation.value = { ...confirmation.value, maps: message.maps };
      else if (cmd === PREVIEW) {
        feedbackKey.value = 'engine.run.no_longer_unreadable';
        refresh();
      } else {
        confirmation.value = null;
        runs.value = runs.value.filter(({ key }) => key !== message.key);
        feedbackKey.value = cmd === REPAIR ? 'dashboard.maps.unreadable.totalCorrectedMapBackTotals' : 'dashboard.maps.unreadable.mapDeleted';
        changed();
      }
    }
    return true;
  }

  const isRepairing = (key) => busy.value === REPAIR && pendingKey.value === key;
  return { scope, runs, confirmation, busy, feedback, open, close, refresh, preview, remove, repair, isRepairing, onMessage, finish };
}
