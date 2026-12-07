import { computed, onBeforeUnmount, reactive, watch } from 'vue';

export const PRICE_RELIABILITY = Symbol('price reliability');
export const confirmationKey = (item) => JSON.stringify([item.league, item.item_id, item.source, item.unit]);
const WAIT_MS = 10_000;

export function usePriceReliability(api, live, refresh) {
  const entries = computed(() => live.price_confirmations ?? null);
  const write = reactive({ pending: null, failed: null });
  let timeout;

  function finish(ok) {
    clearTimeout(timeout);
    const { key, checking } = write.pending;
    if (!ok) write.failed = key;
    write.pending = null;
    if (!ok || checking) refresh();
  }

  function readAfterWrite() {
    write.pending.checking = true;
    // The engine answers this read on the write's FIFO queue. Retry only the read after a disconnect.
    timeout = setTimeout(readAfterWrite, WAIT_MS);
    api.command('price_confirmation_status', { price_request_id: write.pending.id });
  }

  function change(entry) {
    if (write.pending) return;
    const { league, item_id, source, unit, confirmed } = entry;
    const price_request_id = crypto.randomUUID();
    write.pending = { id: price_request_id, key: confirmationKey(entry), item_id, wanted: !confirmed, checking: false };
    write.failed = null;
    timeout = setTimeout(readAfterWrite, WAIT_MS);
    api.command(confirmed ? 'price_unconfirm' : 'price_confirm', { league, item_id, source, unit, price_request_id });
  }

  function onMessage(message) {
    if (!write.pending || message.price_request_id !== write.pending.id) return;
    if (write.pending.checking) {
      if (message.type !== 'price_confirmation_status' || !Array.isArray(message.price_confirmations)) return;
      live.price_confirmations = message.price_confirmations;
      live.price_reliability_revision = message.price_reliability_revision;
      const saved = message.price_confirmations.some((entry) => confirmationKey(entry) === write.pending.key);
      finish(saved === write.pending.wanted);
    } else if (message.type === 'price_reliability') finish(true);
    else if (message.type === 'error') finish(false);
  }

  watch(
    () => live.price_reliability_revision,
    (revision, previous) => {
      if (previous != null && revision !== previous) refresh();
    },
  );
  onBeforeUnmount(() => clearTimeout(timeout));
  return { entries, write, change, onMessage };
}
