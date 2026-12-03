// Falas do Breu usadas pela interface.
// A lógica em mascot.js só sorteia uma variação sem repetir a última do gatilho.
export const MASCOT_NAME = 'Breu';

export const TIP_LINES = {
  'loot-base': ['Base lida para o próximo mapa.', 'Guardei o inventário de antes do mapa.', 'Li a base. Confiro o loot na volta.'],
  'stale-baseline': [
    'Uma entrada deste mapa usou base antiga.',
    'Este mapa tem registro de base antiga.',
    'Uma base antiga pode ter contado itens que já estavam na bolsa.',
  ],
  // Saem no Hideout, depois da segunda entrada (no mapa não há balão): falam do mapa, não do "agora".
  'multi-entry': ['Mesmo mapa de novo. Continuo a mesma conta.', 'Você voltou. Sigo somando neste mapa.', 'Segunda volta no mesmo mapa. Nada foi zerado.'],
  'inventory-unread': [
    'O inventário ainda não foi lido neste mapa.',
    'Sem leitura do inventário, não sei o que caiu.',
    'Falta ler o inventário para fechar a conta.',
  ],
  'new-session': ['Sessão nova, conta zerada. Boa caçada.', 'Página em branco. Vamos ver o que cai hoje.', 'Começamos do zero. Sem pressa.'],
  // Falas provisórias para o inventário quase cheio.
  'inventory-full': ['Inventário quase cheio. Vale esvaziar antes do mapa.', 'Pouco espaço na mochila. O loot pode não caber.'],
  jackpot: ['Isso sim é um mapa. Guarde bem.', 'Olha só o que caiu. Hoje rendeu!', 'Belo achado. Valeu ficar acordado.'],
  loss: ['Esse mapa ficou te devendo. O próximo paga.', 'Nem todo mapa rende. A sessão segue viva.', 'Mapa fraco, acontece. A média é o que conta.'],
};

// Pose de cada gatilho (tabela de falas). No prejuízo é `idle` de propósito.
export const TIP_POSES = {
  'loot-base': 'tip',
  'stale-baseline': 'alert',
  'multi-entry': 'tip',
  'inventory-unread': 'alert',
  'new-session': 'tip',
  'inventory-full': 'alert',
  jackpot: 'happy',
  loss: 'idle',
};

// Nome curto de cada tipo, usado no "Não mostrar de novo" e nas configurações.
export const TIP_LABELS = {
  'loot-base': 'Base do loot',
  'stale-baseline': 'Base antiga',
  'multi-entry': 'Várias entradas no mesmo mapa',
  'inventory-unread': 'Inventário não lido',
  'new-session': 'Sessão nova',
  'inventory-full': 'Inventário quase cheio',
  jackpot: 'Mapa com jackpot',
  loss: 'Mapa no prejuízo',
};

// Guia da primeira sessão na dashboard (docs/mascote-guia.md). Cada passo: até dois balões,
// a pose e o gesto do Breu, e o elemento apontado em cada balão (`data-guide`; null = sem
// destaque, o Breu no centro). Sem mapas ainda, `fallback` troca o alvo.
export const GUIDE_STEPS = [
  {
    id: 'hello',
    lines: ['Oi, eu sou o Breu. Fico de olho no seu loot.', 'São cinco paradas rápidas. Pode pular quando quiser.'],
    pose: 'tip',
    gesture: 'tip-wave',
    sound: 'meow',
    targets: [null, null],
  },
  {
    id: 'loot',
    lines: ['No Hideout eu leio seu inventário. Essa é a base.', 'Loot é só o que entrar depois dela, durante o mapa.'],
    pose: 'tip',
    targets: ['loot', 'loot'],
  },
  {
    id: 'session',
    lines: ['Sessão é um período de jogo que começa do zero.', 'Estratégia é quanto custa entrar no mapa.'],
    pose: 'tip',
    gesture: 'tilt',
    targets: ['session', 'strategies'],
  },
  {
    id: 'overlay',
    lines: ['O overlay fica sobre o jogo, pequeno e quieto.', 'Use este botão para mostrar ou ocultar o overlay.'],
    pose: 'happy',
    targets: ['overlay', 'overlay'],
  },
  {
    id: 'trust',
    lines: ['Lucro é loot menos custo. Eu digo o quanto confio.', 'Selo verde: custo conferido. Âmbar ou *: desconfie.'],
    pose: 'alert',
    targets: ['cost', 'cost'],
    fallback: 'cost-header',
  },
  {
    id: 'hide',
    lines: ['Falo pouco. Se ainda assim cansar, pode me esconder.', 'É em Configurações, na seção Mascote (Breu).'],
    pose: 'idle',
    still: 'ok',
    targets: ['settings', 'settings'],
  },
];
