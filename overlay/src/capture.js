// Estado da captura do inventário (motor: state.capture), em texto curto para o overlay e a
// dashboard. Fases: base (inventário lido no Hideout), reading (lendo a volta), waiting (volta
// esperando o jogo voltar ao foco), done (volta lida), failed (não leu: motivo e o que fazer) e
// pending (entrada sem leitura) e map (base da entrada atual).

export const BASE_LABEL = { none: 'Sem base', stale: 'Base antiga', fresh: 'Base lida' };

// Motivo da falha → o que aconteceu e o que o jogador faz. Código desconhecido: o texto do motor.
export const REASONS = {
  no_focus: ['o jogo perdeu o foco', 'abra o inventário no Hideout'],
  left_hideout: ['você saiu do Hideout antes da leitura', 'abra o inventário no Hideout'],
  dark_screen: ['a tela ficou escura', 'abra o inventário no Hideout'],
  key_blocked: ['a tecla do inventário não foi enviada', 'solte Ctrl/Shift/Alt e abra o inventário'],
  no_key: ['a tecla do inventário não foi confirmada', 'abra o inventário no Hideout ou confirme a tecla nas Configurações'],
  grid_timeout: ['o inventário não apareceu', 'abra o inventário (I) no Hideout'],
  no_icons: ['os ícones não carregaram a tempo', 'abra o inventário de novo no Hideout'],
  chat_open: ['o chat estava aberto', 'feche o chat e abra o inventário'],
  read_error: ['a grade não pôde ser lida', 'abra o inventário no Hideout'],
  blank_cells: ['a leitura veio incompleta', 'abra o inventário no Hideout'],
  unread_items: ['há itens de valor sem leitura', 'abra o inventário no Hideout'],
  unique_reader_off: ['o leitor de únicos está indisponível', 'reabra o TrueDiv e, se o problema persistir, reinstale'],
  no_base: ['faltou uma leitura válida do inventário antes do mapa', 'abra o inventário no Hideout antes de entrar'],
  return_mismatch: ['a volta não bateu com a leitura seguinte', 'deixe o inventário parado ao voltar do mapa'],
  return_unproven: ['o inventário mudou ou ficou aberto sem leitura antes desta', 'ao voltar, abra o inventário e deixe parado 1 s antes de mexer'],
  mouse_over_items: ['o mouse estava sobre itens que mudaram', 'deixe o inventário parado 1 s, sem o mouse sobre os itens'],
  game_unfocused: ['o jogo perdeu o foco', 'volte ao jogo no Hideout'],
  game_closed: ['o jogo foi fechado antes da leitura', 'abra o inventário no Hideout na próxima volta'],
};

const count = (value) => (Array.isArray(value) ? value.length : Number(value) || 0);
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const clock = (iso) => (iso ? new Date(iso).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' }) : '');

// Há uma volta esperando leitura? Só o `return_pending` do motor responde (sem ele: não há).
export const returnPending = (capture) => capture?.return_pending === true;

export function reasonOf(capture) {
  const known = REASONS[capture?.reason];
  if (known) return { what: known[0], todo: known[1] };
  return { what: capture?.reason || 'motivo desconhecido', todo: 'abra o inventário no Hideout' };
}

// { tone, text, short, action, detail }: tone = quiet (cinza), busy (lendo), good (verde),
// warn (âmbar) ou bad (vermelho). `short` cabe na barra mínima e no chip da dashboard (≤ 24
// caracteres nos tons calmos; falha e pendência trocam o motivo pela ação).
// `stale` é histórico da run. A fase `map` descreve a base da entrada atual.
export function captureView(capture, { stale = false } = {}) {
  if (!capture?.phase) return null;
  const items = count(capture.items);
  const uncertain = count(capture.uncertain);
  const unsure = uncertain ? ` · ${plural(uncertain, 'incerto', 'incertos')}` : '';
  if (capture.phase === 'map') {
    if (capture.reason === 'no_base') {
      return {
        tone: 'warn',
        text: `${BASE_LABEL.none} neste mapa`,
        short: `${BASE_LABEL.none} · abra o inventário no Hideout`,
        action: 'abra o inventário no Hideout antes do próximo mapa',
        detail: 'O loot desta entrada ficará fora da conta automática. Abra o inventário no Hideout e espere a leitura antes do próximo mapa.',
      };
    }
    return {
      tone: 'quiet',
      text: `${BASE_LABEL.fresh} para este mapa`,
      short: `${BASE_LABEL.fresh} · mapa atual`,
      detail: `O inventário lido no Hideout às ${clock(capture.base_at)} é a base desta entrada. O loot é calculado na volta.`,
    };
  }
  if (capture.phase === 'failed') {
    const { what, todo } = reasonOf(capture);
    return {
      tone: 'bad',
      text: `Volta não lida: ${what}`,
      short: 'Não lida · abra o inventário',
      action: todo,
      detail: `Volta não lida: ${what}. O que fazer: ${todo}.`,
    };
  }
  if (capture.phase === 'waiting') {
    // Sem limite de tempo e sem tecla: lê quando o jogo voltar ao foco (ou o jogador abrir o inventário).
    return {
      tone: 'busy',
      text: 'A volta espera o jogo',
      short: 'Esperando o jogo',
      action: 'volte ao PoE 2 para ler',
      detail: 'A volta do mapa será lida quando o jogo voltar ao foco. Nenhuma tecla é enviada enquanto isso.',
    };
  }
  if (capture.phase === 'pending' && capture.base_lost && !returnPending(capture)) {
    const readerOff = capture.reason === 'unique_reader_off';
    return {
      tone: 'bad',
      text: 'Base perdida',
      short: readerOff ? 'Base perdida · reabra o TrueDiv' : 'Base perdida · reabra o inventário',
      action: readerOff ? reasonOf(capture).todo : 'reabra o inventário antes do mapa',
      detail: readerOff
        ? 'O leitor de únicos está indisponível. Reabra o TrueDiv e, se o problema persistir, reinstale.'
        : 'Reabra o inventário no Hideout e espere a confirmação antes de entrar no mapa. Se já estiver aberto, deixe a grade parada e tire o mouse dos itens.',
    };
  }
  if (capture.phase === 'pending' && capture.reason === 'no_base') {
    const todo = 'abra o inventário no Hideout e espere a leitura';
    return {
      tone: 'warn',
      text: `${BASE_LABEL.none} para o próximo mapa`,
      short: `${BASE_LABEL.none} · abra o inventário`,
      action: todo,
      detail: 'Abra o inventário no Hideout e espere a confirmação da base antes de entrar no mapa.',
    };
  }
  if (capture.phase === 'pending' && capture.reason === 'unique_reader_off') {
    const { what, todo } = reasonOf(capture);
    return {
      tone: 'warn',
      text: `Leitura pendente: ${what}`,
      short: 'Reabra o TrueDiv',
      action: todo,
      detail: `Leitura pendente: ${what}. O que fazer: ${todo}.`,
    };
  }
  if (capture.phase === 'pending' && capture.reason === 'mouse_over_items' && !returnPending(capture)) {
    // O tooltip cobre células que mudaram: só dá para confirmar a base com o mouse fora dos itens.
    const { what, todo } = reasonOf(capture);
    return {
      tone: 'warn',
      text: `Base incompleta: ${what}`,
      short: 'Base incompleta · tire o mouse dos itens',
      action: todo,
      detail: `Base incompleta: ${what} e o tooltip cobre a leitura. O que fazer: ${todo}; a leitura seguinte vira a base.`,
    };
  }
  if (capture.phase === 'pending' && ['unread_items', 'blank_cells'].includes(capture.reason) && !returnPending(capture)) {
    // Só a base saiu suja (item no cursor, em movimento ou sob o tooltip): nada se perdeu ainda.
    const n = Math.max(1, uncertain);
    const what = n === 1 ? 'um item não foi lido' : `${n} itens não foram lidos`;
    const todo = 'deixe o inventário parado 1 s, sem o mouse sobre os itens';
    return {
      tone: 'warn',
      text: `Base incompleta: ${what}`,
      short: 'Base incompleta · deixe parado 1 s',
      action: todo,
      detail: `Base incompleta: ${what} (item no cursor, em movimento ou sob o tooltip). O que fazer: ${todo}; a próxima leitura completa vira a base.`,
    };
  }
  if (capture.phase === 'pending') {
    if (capture.reason) {
      const { what, todo } = reasonOf(capture);
      return {
        tone: 'warn',
        text: `Leitura pendente: ${what}`,
        short: 'Ainda não lida · abra o inventário',
        action: todo,
        detail: `Leitura pendente: ${what}. O loot fica incompleto até uma leitura completa no Hideout. O que fazer: ${todo}.`,
      };
    }
    return {
      tone: 'warn',
      text: 'Volta ainda não lida',
      short: 'Ainda não lida · abra o inventário',
      action: 'abra o inventário no Hideout',
      detail: 'A volta deste mapa ainda não foi lida: o loot fica de fora até a leitura. Abra o inventário no Hideout.',
    };
  }
  if (capture.phase === 'reading') {
    return { tone: 'busy', text: 'Lendo a volta…', short: 'Lendo a volta…', detail: 'Lendo o inventário da volta do mapa.' };
  }
  if (stale && capture.phase === 'done') {
    return {
      tone: 'warn',
      text: `${BASE_LABEL.stale} em uma entrada deste mapa`,
      short: `${BASE_LABEL.stale} · mapa anterior`,
      detail:
        'Uma entrada deste mapa usou uma base antiga. O loot pode incluir itens que já estavam no inventário. A leitura da volta é a base do próximo mapa.',
    };
  }
  if (capture.phase === 'done') {
    const gained = count(capture.gained);
    const base = capture.base_at ? ` Base desta entrada lida às ${clock(capture.base_at)}.` : '';
    const nextBase = ' A leitura da volta é a base do próximo mapa.';
    return gained
      ? {
          tone: 'good',
          text: `Volta lida · +${plural(gained, 'item', 'itens')}${unsure}`,
          short: `Volta lida · +${plural(gained, 'item', 'itens')}`,
          detail: `Volta lida às ${clock(capture.at)}: ${plural(gained, 'item novo', 'itens novos')}${unsure}.${base}${nextBase}`,
        }
      : {
          tone: 'quiet',
          text: `Volta lida · sem drops${unsure}`,
          short: 'Volta lida · sem drops',
          detail: `Nada novo no inventário às ${clock(capture.at)}.${base}${nextBase}`,
        };
  }
  if (capture.phase === 'base') {
    const at = clock(capture.at || capture.base_at);
    // Base nova, mas a volta anterior ficou de fora (sem base ou não conferida): aviso, sem esconder a base.
    const previous = ['no_base', 'return_mismatch', 'return_unproven'].includes(capture.reason);
    if (previous) {
      const { what } = reasonOf(capture);
      return {
        tone: 'warn',
        text: `${BASE_LABEL.fresh} para o próximo mapa`,
        short: `${BASE_LABEL.fresh} · volta sem loot apurado`,
        action: 'o loot da entrada anterior ficou de fora',
        detail: `Inventário lido no Hideout às ${at}. O loot da entrada anterior ficou de fora porque ${what}.`,
      };
    }
    return {
      tone: 'quiet',
      text: `${BASE_LABEL.fresh} para o próximo mapa`,
      short: `${BASE_LABEL.fresh} · próximo mapa`,
      detail: `Inventário lido no Hideout às ${at} (${plural(items, 'item', 'itens')}): o loot do próximo mapa é o que entrar a partir daqui.`,
    };
  }
  return null;
}

// O overlay só mostra o status da leitura quando há problema, pendência, base antiga ou espera de foco.
export function captureAlert(capture, options) {
  const view = captureView(capture, options);
  return Boolean(view && (['warn', 'bad'].includes(view.tone) || capture?.phase === 'waiting'));
}
