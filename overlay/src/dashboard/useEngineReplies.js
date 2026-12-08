import { language, t } from '../i18n/index.js';
// Engine replies that only become dashboard data: catalogs, map review,
// capture health, Settings › Data, session receipt, price vote, and database backups.
import { onBeforeUnmount, reactive, ref } from 'vue';
import { createPending } from './clickGuard.js';

function useFileSave(timeoutKey) {
  const busy = ref(false);
  const result = ref(null);
  let attempt = null;
  const pending = createPending({
    timeoutMs: 120_000,
    onTimeout: () =>
      finish({
        ok: false,
        get message() {
          return t(timeoutKey);
        },
      }),
  });
  function finish(reply) {
    pending.done();
    attempt = null;
    busy.value = false;
    result.value = reply?.ok == null ? null : reply;
  }
  function start() {
    if (busy.value) return false;
    attempt = {};
    busy.value = true;
    result.value = null;
    return true;
  }
  async function invoke(request, expectEngineReply = false) {
    const current = attempt;
    // While the Windows picker is open, the choice belongs to the player.
    pending.done();
    let reply;
    try {
      reply = await request();
    } catch {
      reply = {
        ok: false,
        get message() {
          return t('dashboard.useEngineReplies.couldRequestSaveTry');
        },
      };
    }
    if (current !== attempt) return;
    if (expectEngineReply && reply?.ok === true) pending.start();
    else finish(reply);
  }
  onBeforeUnmount(() => finish(null));
  return { busy, result, start, waitForEngine: pending.start, finish, invoke };
}

export function useEngineReplies(api) {
  const catalog = ref([]);
  // Review catalog: the currency catalog plus uniques and additional monetary items the reader recognizes.
  const labelCatalog = ref([]);
  const runCheck = ref(null); // cells and baselines of the selected map (run_check response)
  const captureHealth = ref(null); // capture health (capture_health response)
  const report = useFileSave('dashboard.useEngineReplies.truedivDidReceiveConfirmationReportTime');
  const dataInfo = reactive({
    usage: null,
    readingRecordsRevision: 0,
    readingPreviewsPending: 0,
    preview: null,
    bundle: report.result,
    captures: null,
    savingBundle: report.busy,
    saveBundle: () => report.start() && report.invoke(() => api.saveSupportBundle(), true),
  });
  const receipt = ref(null); // open session receipt (F2) and the outcome of its export
  const csv = useFileSave('dashboard.useEngineReplies.engineTookTooLongPrepareCsv');
  let exportSession = null;
  const voteResult = ref(null);
  const priceResult = ref(null);
  // Database backups (Settings › Backups): requested when Settings opens.
  const backups = ref(null);
  function exportCsv(session) {
    if (!csv.start()) return;
    exportSession = session;
    csv.waitForEngine();
    api.command('session_csv', { session, language: language.value });
  }
  function saveCsv({ session, filename, text }) {
    if (!csv.busy.value || session !== exportSession) return;
    exportSession = null;
    if (session !== receipt.value?.session.id) csv.finish(null);
    else csv.invoke(() => api.saveCsv(filename, text));
  }
  // true if the message was one of those responses (and has already become data).
  function onMessage(message) {
    if (message.type === 'catalog') {
      if (message.scope === 'label') labelCatalog.value = message.items;
      else catalog.value = message.items;
    } else if (message.type === 'run_check') runCheck.value = message;
    else if (message.type === 'capture_health') captureHealth.value = message;
    else if (message.type === 'data_usage') dataInfo.usage = message;
    else if (message.type === 'support_preview') dataInfo.preview = message.files;
    else if (message.type === 'capture_preview')
      dataInfo.captures = message; // F10: what would be removed, before deleting
    else if (message.type === 'support_bundle') report.finish(message);
    else if (message.type === 'session_receipt') [receipt.value, csv.result.value] = [message, null];
    else if (message.type === 'session_csv') saveCsv(message);
    else if (message.type === 'error' && (message.undelivered ?? message.cmd) === 'session_csv' && csv.busy.value && exportSession !== null) {
      exportSession = null;
      csv.finish({ ...message, ok: false });
      return false; // also keep the notice the dashboard was already displaying
    } else if (message.type === 'error' && message.cmd === 'support_bundle' && report.busy.value) {
      report.finish({ ...message, ok: false });
      return false;
    } else if (message.type === 'vote_result') voteResult.value = message;
    else if (message.type === 'price_refresh') priceResult.value = message;
    else if (message.type === 'state') {
      dataInfo.readingRecordsRevision = message.reading_records_revision ?? dataInfo.readingRecordsRevision;
      dataInfo.readingPreviewsPending = message.reading_previews_pending ?? dataInfo.readingPreviewsPending;
      const updates = message.prices?.updates;
      const feeds = priceResult.value?.feeds;
      if (
        updates &&
        feeds &&
        Object.entries(feeds).some(([name, status]) =>
          status === 'awaiting_snapshot' ? updates[name] !== status : status === 'failed' && updates[name] === null,
        )
      ) {
        priceResult.value = null;
      }
      return false;
    } else if (message.type === 'backups') backups.value = message;
    else if (message.type === 'error' && (message.cmd === 'backups' || message.undelivered === 'backups')) backups.value = { error: true };
    else if (message.type === 'notice' && message.backup_id) {
      backups.value = null; // Backup completed and the engine is checking the updated list.
      return false;
    } else if (message.type === 'error' && message.cmd === 'backup_restore' && message.backup_name && backups.value?.items) {
      backups.value = {
        ...backups.value,
        items: backups.value.items.map((item) => (item.name === message.backup_name ? { ...item, restorable: false, reason_message: message } : item)),
      };
      return false;
    } else return false;
    return true;
  }
  return {
    catalog,
    labelCatalog,
    runCheck,
    captureHealth,
    dataInfo,
    receipt,
    exported: csv.result,
    exporting: csv.busy,
    exportCsv,
    voteResult,
    priceResult,
    backups,
    onMessage,
  };
}
