// Preferences in two windows of the same origin without either overwriting the other's newer choice. Each key carries its choice
// timestamp (`_at`) and the newest wins regardless of window. The recipient of the `storage` event does not rewrite; the window making the change
// rereads storage and writes only the keys it changed. No Vue or DOM: tested in tools/settings_sync_cases.mjs.
const STAMPS = '_at';
const object = (value) => (value !== null && typeof value === 'object' && !Array.isArray(value) ? value : {});
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// Parse saved text into an object; corrupt, empty, or other types open as if nothing was saved.
export function parseSaved(text) {
  try {
    return object(JSON.parse(text));
  } catch {
    return {};
  }
}

const stampOf = (doc, key) => {
  const at = object(doc[STAMPS])[key];
  return key in doc && Number.isFinite(at) ? at : 0;
};
const keysOf = (doc) => Object.keys(doc).filter((key) => key !== STAMPS);

// Values in `theirs` that take precedence over `ours`: a newer choice, or a field missing here (including from a newer
// version of the app). Ties on timestamp use a fixed criterion so both windows arrive at the same value.
function winner(ours, theirs, key) {
  if (!(key in theirs) || same(ours[key], theirs[key])) return key in theirs && stampOf(theirs, key) > stampOf(ours, key);
  const [mine, other] = [stampOf(ours, key), stampOf(theirs, key)];
  if (mine !== other) return other > mine;
  return mine === 0 || JSON.stringify(theirs[key]) > JSON.stringify(ours[key]);
}

// `{ doc, taken }`: merged result and the keys taken from `theirs`.
export function mergeSaved(ours, theirs) {
  const taken = keysOf(theirs).filter((key) => winner(ours, theirs, key));
  const doc = { ...ours, [STAMPS]: { ...object(ours[STAMPS]) } };
  for (const key of taken) {
    doc[key] = theirs[key];
    if (stampOf(theirs, key)) doc[STAMPS][key] = stampOf(theirs, key);
  }
  return { doc, taken };
}

// This window's replica. `storage`: { read(): text, write(text) }. `now`: ms.
export function createReplica(storage, now = Date.now) {
  let doc = parseSaved(storage.read());

  function write() {
    try {
      storage.write(JSON.stringify(doc));
    } catch {
      // Without storage permission, continue in memory only.
    }
  }
  function take(theirs) {
    const { doc: next, taken } = mergeSaved(doc, theirs);
    doc = next;
    return taken;
  }
  return {
    doc: () => doc,
    // Choices from this window ({ key: value }). Fixed `stamp`: a value that loses to any choice (default migration).
    // Return the keys the other window saved in the meantime.
    change(values, stamp = null) {
      const taken = take(parseSaved(storage.read()));
      const at = { ...object(doc[STAMPS]) };
      if (stamp != null) values = Object.fromEntries(Object.entries(values).filter(([key]) => stamp >= stampOf(doc, key)));
      for (const key of Object.keys(values)) at[key] = stamp ?? Math.max(now(), stampOf(doc, key) + 1);
      doc = { ...doc, ...values, [STAMPS]: at };
      write();
      return taken.filter((key) => !(key in values));
    },
    // The other window wrote: return the keys that now apply here. Write only if it had not seen a choice from this
    // window (both wrote at the same time): the repair carries both choices and does not echo back.
    receive(text) {
      const taken = new Set([...take(parseSaved(text)), ...take(parseSaved(storage.read()))]);
      if (mergeSaved(parseSaved(storage.read()), doc).taken.length) write();
      return [...taken];
    },
  };
}
