// Preferências em duas janelas da mesma origem, sem uma apagar a escolha mais nova da outra. Cada chave leva a hora da
// escolha (campo `_at`) e a mais nova vence, venha de que janela vier. Quem recebe o evento `storage` não regrava; quem muda
// relê o que está gravado e grava só as chaves que mudou. Sem Vue nem DOM: testado em tools/settings_sync_cases.mjs.
const STAMPS = '_at';
const object = (value) => (value !== null && typeof value === 'object' && !Array.isArray(value) ? value : {});
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// O texto gravado vira objeto; corrompido, vazio ou de outro tipo abre como nada gravado.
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

// O que está em `theirs` e vale mais que `ours`: escolha mais nova, ou campo que aqui não existe (inclusive de uma versão mais
// nova do app). Empate na mesma hora: um critério fixo, para as duas janelas chegarem ao mesmo valor.
function winner(ours, theirs, key) {
  if (!(key in theirs) || same(ours[key], theirs[key])) return key in theirs && stampOf(theirs, key) > stampOf(ours, key);
  const [mine, other] = [stampOf(ours, key), stampOf(theirs, key)];
  if (mine !== other) return other > mine;
  return mine === 0 || JSON.stringify(theirs[key]) > JSON.stringify(ours[key]);
}

// `{ doc, taken }`: os dois juntos e as chaves que vieram de `theirs`.
export function mergeSaved(ours, theirs) {
  const taken = keysOf(theirs).filter((key) => winner(ours, theirs, key));
  const doc = { ...ours, [STAMPS]: { ...object(ours[STAMPS]) } };
  for (const key of taken) {
    doc[key] = theirs[key];
    if (stampOf(theirs, key)) doc[STAMPS][key] = stampOf(theirs, key);
  }
  return { doc, taken };
}

// Réplica desta janela. `storage`: { read(): texto, write(texto) }. `now`: ms.
export function createReplica(storage, now = Date.now) {
  let doc = parseSaved(storage.read());

  function write() {
    try {
      storage.write(JSON.stringify(doc));
    } catch {
      // Sem permissão de storage, segue só em memória.
    }
  }
  function take(theirs) {
    const { doc: next, taken } = mergeSaved(doc, theirs);
    doc = next;
    return taken;
  }
  return {
    doc: () => doc,
    // Escolhas desta janela ({ chave: valor }). `stamp` fixo: valor que perde de qualquer escolha (a migração dos padrões).
    // Devolve as chaves que a outra janela tinha gravado nesse meio tempo.
    change(values, stamp = null) {
      const taken = take(parseSaved(storage.read()));
      const at = { ...object(doc[STAMPS]) };
      if (stamp != null) values = Object.fromEntries(Object.entries(values).filter(([key]) => stamp >= stampOf(doc, key)));
      for (const key of Object.keys(values)) at[key] = stamp ?? Math.max(now(), stampOf(doc, key) + 1);
      doc = { ...doc, ...values, [STAMPS]: at };
      write();
      return taken.filter((key) => !(key in values));
    },
    // A outra janela gravou: devolve as chaves que passam a valer aqui. Só grava se ela não tinha visto uma escolha desta
    // janela (as duas gravaram ao mesmo tempo): o conserto leva as duas escolhas e não volta como eco.
    receive(text) {
      const taken = new Set([...take(parseSaved(text)), ...take(parseSaved(storage.read()))]);
      if (mergeSaved(parseSaved(storage.read()), doc).taken.length) write();
      return [...taken];
    },
  };
}
