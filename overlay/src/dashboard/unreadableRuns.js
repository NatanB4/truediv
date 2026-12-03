import { ref } from 'vue';

const LIST = 'unreadable_runs';
const PREVIEW = 'unreadable_preview';
const REPAIR = 'unreadable_repair';
const DELETE = 'unreadable_delete';
// O protocolo atual não diferencia validação de falha interna. Só textos conhecidos podem ir para a tela.
const EXPECTED_ERRORS = new Set([
  'Período inválido.',
  'Confirme a exclusão de 1 mapa.',
  'Mapa inválido.',
  'Esse mapa já saiu da lista de ilegíveis.',
  'A soma dos itens não corrige o problema desse mapa.',
  'Ação inválida para esse mapa.',
  'Pedido com número fora da faixa; nada foi alterado.',
  'Banco travado por outro programa; nada foi alterado, tente de novo.',
]);
export const SHOW_UNREADABLE = Symbol('showUnreadable');
export const UNREADABLE_LABEL = 'Ver os mapas ilegíveis';

const REASONS = {
  loot_mismatch: 'O total gravado é diferente da soma dos itens do mapa.',
  negative_duration: 'A duração gravada é negativa.',
  invalid_price: 'Há um preço ou uma quantidade inválida nos itens.',
  invalid_loot: 'A lista gravada de itens está danificada.',
  invalid_date: 'A data de início ou de fim está ilegível.',
  invalid_number: 'Há um número inválido no registro do mapa.',
  invalid_cost_or_quotes: 'O custo de entrada ou as cotações estão ilegíveis.',
  invalid_exclusions: 'A lista de itens marcados como “não foi drop” está ilegível.',
};

export const unreadableReason = (reason) => REASONS[reason] ?? 'Há um campo ilegível no registro do mapa.';

export function useUnreadableRuns(api, changed = () => {}) {
  const scope = ref(null);
  const runs = ref(null);
  const confirmation = ref(null);
  const busy = ref(null);
  const feedback = ref('');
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
      feedback.value =
        cmd === DELETE || cmd === REPAIR
          ? 'O motor ainda não confirmou o resultado. Atualize a lista para conferir.'
          : 'O motor demorou para responder. Atualize a lista para tentar de novo.';
    }, 12000);
    timer.unref?.();
  }

  function refresh() {
    if (!scope.value || busy.value) return;
    runs.value = confirmation.value = null;
    send(LIST, scope.value);
  }

  function open(selection = {}) {
    if (!selection || busy.value) return;
    const { session, range = 'all', league } = selection;
    scope.value = { ...(session == null ? {} : { session }), range, ...(league == null ? {} : { league }) };
    feedback.value = '';
    refresh();
  }

  function close() {
    if (busy.value === DELETE || busy.value === REPAIR) return;
    finish();
    scope.value = confirmation.value = null;
  }

  function preview(run) {
    if (busy.value || !runs.value?.some(({ key }) => key === run.key)) return;
    feedback.value = '';
    confirmation.value = { run };
    send(PREVIEW, { key: run.key });
  }

  function remove() {
    if (busy.value || confirmation.value?.maps !== 1) return;
    send(DELETE, { key: confirmation.value.run.key, confirm: true, maps: confirmation.value.maps });
  }

  function repair(run) {
    if (busy.value || !runs.value?.some(({ key, can_repair }) => key === run.key && can_repair)) return;
    feedback.value = '';
    confirmation.value = null;
    send(REPAIR, { key: run.key });
  }

  function onMessage(message) {
    const cmd = busy.value;
    if ((message.type === REPAIR || message.type === DELETE) && message.type !== cmd) {
      // O motor pode concluir depois de o prazo da interface acabar.
      changed();
      return true;
    }
    if (!cmd) return false;
    if (message.type === 'error' && (message.undelivered ?? message.cmd) === cmd) {
      finish();
      confirmation.value = null;
      runs.value = null;
      feedback.value = EXPECTED_ERRORS.has(message.message)
        ? message.message
        : cmd === DELETE || cmd === REPAIR
          ? 'Não foi possível confirmar a alteração. Atualize a lista para conferir.'
          : 'Não foi possível consultar os mapas ilegíveis. Tente atualizar a lista.';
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
        feedback.value = 'Esse mapa já saiu da lista de ilegíveis.';
        refresh();
      } else {
        confirmation.value = null;
        runs.value = runs.value.filter(({ key }) => key !== message.key);
        feedback.value = cmd === REPAIR ? 'Total corrigido. O mapa voltou às somas.' : 'Mapa excluído.';
        changed();
      }
    }
    return true;
  }

  const isRepairing = (key) => busy.value === REPAIR && pendingKey.value === key;
  return { scope, runs, confirmation, busy, feedback, open, close, refresh, preview, remove, repair, isRepairing, onMessage, finish };
}
