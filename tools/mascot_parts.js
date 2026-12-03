// Desenho do Breu em pixel art 24x24: paleta e partes desenhadas a mão (orelhas, rosto, olhos,
// corpos, caudas, patas, efeitos e os quadros de perfil). Quem monta os quadros é o
// tools/mascot_pixel.js; aqui só há dados. Cada parte é uma lista de retalhos
// [linha, coluna, texto], em que '.' não pinta.
//
// Luz de cima e da esquerda: `h` é o contorno iluminado (alto da cabeça, das orelhas e da
// cauda), `o` o contorno na sombra. O corpo é quase da cor do painel do overlay; quem dá o
// volume é o contorno.
const N = 24;
const E = '.'.repeat(N);

// Cores com 8 dígitos são semitransparentes (meio pixel sobre qualquer fundo).
const COL = {
  o: '#3a4152', // contorno
  h: '#5d6884', // contorno iluminado
  k: '#14161c', // corpo
  s: '#262b38', // linha interna; também o meio-tom entre contorno e corpo
  y: '#f2c14e', // olhos e efeitos
  a: '#c8902f', // sombra do olho, olho fechado
  b: '#836b35', // meio-tom entre olho e corpo (pálpebra e pupila a meio pixel)
  w: '#fff1c2', // brilho
  p: '#e88aa2', // nariz, bochechas, língua
  q: '#a85f78', // dentro da orelha e da boca
  O: '#3a415280', // meio pixel de contorno
  H: '#5d688480', // meio pixel de contorno iluminado
  u: '#00000052', // sombra no chão
  v: '#00000029', // ponta da sombra
};
// Meio pixel entre dois vizinhos (quadros intermediários a meio pixel): só os pares que o
// desenho usa; par novo dá erro no gerador em vez de inventar cor.
const MIX = { '.o': 'O', '.h': 'H', ko: 's', hk: 'o', ho: 'o', ks: 's', os: 'o', hs: 'o', '.O': '.', '.H': '.' };

const rows = (list, r0 = 0) =>
  list.map((text, i) => {
    if (text.length !== N) throw new Error(`linha ${r0 + i} com ${text.length} colunas: ${text}`);
    return [r0 + i, 0, text];
  });
// Espelha em torno do eixo da cabeça (entre as colunas 9 e 10).
const mirror = (patches) => patches.map(([r, c, s]) => [r, 19 - (c + s.length - 1), [...s].reverse().join('')]);

// ---------- cabeça de frente (linhas 2-13): orelhas + rosto ----------
const EARS = {
  idle: rows(['....h..........h........', '...hkh........hko.......', '..hkqkh......hkqko......', '..hkqkkhhhhhhkkqko......'], 2),
  // em pé e mais juntas (alerta, dica)
  up: rows(['.....h........h.........', '....hkh......hko........', '...hkqkh....hkqko.......', '..hkkqkkhhhhkkqkko......'], 2),
  // a da direita dobrada (orelha mexendo); `twitchL` é a outra
  twitch: rows(['....h...................', '...hkh..........hh......', '..hkqkh......hhhkko.....', '..hkqkkhhhhhhkkqko......'], 2),
  twitchL: rows(['...............h........', '...hh.........hko.......', '..hkkhhh.....hkqko......', '..hkqkkhhhhhhkkqko......'], 2),
  // caídas (triste, sonolento): as mesmas duas pontas, 1 px mais baixas e viradas para fora; a
  // cabeça não muda de forma
  droop: rows([E, '...h............h.......', '..hqkh........hkqo......', '..hkqkkhhhhhhkkqko......'], 2),
};
const FACE = rows(
  [
    '.hsskkkkkkkkkkkkkko.....',
    '.hskkkkkkkkkkkkkkko.....',
    '.hkkkkkkkkkkkkkkkko.....',
    '.okkkkkkkkkkkkkkkko.....',
    '.okkkkkkkkkkkkkkkko.....',
    '..okkkkkkppkkkkkko......',
    '...okkkkskkskkkko.......',
    '....oossssssssoo........',
  ],
  6,
);
const MOUTH = {
  yawnSmall: [[12, 8, 'kqqk']],
  // boca aberta: com o nariz, um bloco rosa de 2x2 (o contorno da cabeça não muda)
  yawnOpen: [[12, 8, 'kppk']],
  tongue: [[12, 8, 'kpkk']],
  smile: [[12, 8, 'skks']],
};
// Olhos 3x3 nas linhas 8-10 (colunas 5-7 e 12-14): brilho em cima à esquerda, sombra embaixo à direita.
const eyes = (l, r = l, r0 = 8) => [...l.map((s, i) => [r0 + i, 5, s]), ...r.map((s, i) => [r0 + i, 12, s])];
const OPEN = ['wyy', 'yky', 'yya'];
const JOY = ['kyk', 'yky', 'kkk'];
const BLUSH = [
  [11, 3, 'pp'],
  [11, 15, 'pp'],
];
const EYES = {
  open: eyes(OPEN),
  // pálpebra descendo: um terço (meio pixel na linha de cima), dois terços, fechado
  lid1: eyes(['bbb', 'yky', 'yya']),
  lid2: eyes(['kkk', 'bbb', 'yya']),
  shut: eyes(['kkk', 'kkk', 'aaa']),
  half: eyes(['kkk', 'yyy', 'yya']),
  wide: [[7, 5, 'yyy'], [7, 12, 'yyy'], ...eyes(['wyy', 'yky', 'yya'])],
  lookL: eyes(['wyy', 'kyy', 'yya']),
  lookR: eyes(['wyy', 'yyk', 'yya']),
  lookL1: eyes(['wyy', 'bby', 'yya']), // pupila a meio pixel
  lookR1: eyes(['wyy', 'ybb', 'yya']),
  lookU: eyes(['wyy', 'yky', 'yyy', 'yya'], undefined, 7),
  joy: [...eyes(JOY), ...BLUSH],
  wink: [...eyes(JOY, OPEN), ...BLUSH],
  // tristes: fechados, em arco para baixo
  sad: eyes(['kkk', 'yky', 'kyk']),
};

// ---------- corpos (linhas 13-22) ----------
const SIT = rows(
  [
    '....okkkkkkkkkko........',
    '.....okkkkkkkko.........',
    '.....okkkkkkkko.........',
    '....okkkkkkkkkko........',
    '....okkkkkkkkkko........',
    '...okkkkkkkkkkkko.......',
    '...okkskkkkkkskko.......',
    '...okkskkookkskko.......',
    '...okkskokkokskko.......',
    '....oooooooooooo........',
  ],
  13,
);
// Respirando: os flancos (linhas 15-17) abrem 1 px de cada lado.
const SIT_BREATH = [...SIT, [15, 4, 'okkkkkkkkkko'], [16, 3, 'okkkkkkkkkkkko'], [17, 3, 'okkkkkkkkkkkko']];
// Arrepiado: pontas de pelo no contorno.
const FLUFF = [...SIT, [15, 4, 'o'], [17, 3, 'o'], [19, 2, 'o'], [15, 15, 'o'], [21, 2, 'o']];
const HEAD_FLUFF = [
  [7, 0, 'h'],
  [9, 0, 'o'],
  [5, 1, 'h'],
  [8, 19, 'o'],
];
// Agachado (antes do pulo, pouso): mais baixo e mais largo.
const SQUAT = rows(
  [
    '...okkkkkkkkkkkko.......',
    '..okkkkkkkkkkkkkko......',
    '..okkkkkkkkkkkkkko......',
    '..okkskkkkkkkkskko......',
    '..okkskkkookkkskko......',
    '..okkskkokkokkskko......',
    '...oooooooooooooo.......',
  ],
  16,
);
// Pão: corpo baixo e largo, patas guardadas, ponta da cauda aparecendo à direita.
const LOAF = rows(
  [
    '...oooooooooooooo.......',
    '..okkkkkkkkkkkkkko......',
    '.okkkkkkkkkkkkkkkko.....',
    '.okkkkkkkkkkkkkkkkoo....',
    '.okkkkkkkkkkkkkkkkkko...',
    '.okkkkssskkkksssskkko...',
    '..oooooooooooooooooo....',
  ],
  16,
);
// Espreguiçando: traseiro para cima, atrás da cabeça; patas da frente esticadas no chão.
const STRETCH = [
  ...rows(['......oooooooo..........', '....ookkkkkkkkoo........', '...okkkkkkkkkkkko.......', '...okkkkkkkkkkkko.......', '...okkkkkkkkkkkko.......', '...okkkkkkkkkkkko.......'], 3),
  ...rows(['..okkkskkkkkkskkko......', '..okkkskkookkskkko......', '..okkkskokkokskkko......', '...oooooooooooooo.......'], 19),
];

// ---------- caudas (à direita do corpo) ----------
const BASE = [
  [18, 16, 'oookko'],
  [19, 16, 'kkkkko'],
  [20, 16, 'kkkko'],
  [21, 16, 'oooo'],
];
// Parte de cima da cauda em repouso (linhas 13-17): é ela que balança.
const SWAY = [
  [13, 20, 'h'],
  [14, 19, 'hko'],
  [15, 19, 'hkko'],
  [16, 18, 'hkko'],
  [17, 18, 'okko'],
];
// Em pé, contornando a bochecha por fora.
const UP = [
  [6, 21, 'h'],
  [7, 20, 'hko'],
  [8, 20, 'hkko'],
  [9, 20, 'hkko'],
  [10, 20, 'okko'],
  [11, 20, 'okko'],
  [12, 19, 'okko'],
  [13, 19, 'okko'],
  [14, 19, 'okko'],
  [15, 18, 'okko'],
  [16, 18, 'okko'],
  [17, 18, 'okko'],
];
const TAIL = {
  mid: [...SWAY, ...BASE],
  up: [...UP, ...BASE],
  // 1 px mais baixa (a ponta sobe e desce no laço da dica)
  upLow: [[7, 21, 'h'], [8, 20, 'hko'], ...UP.slice(3), ...BASE],
  // em pé e mais curta (alerta): tensa, sem curva
  upShort: [[9, 20, 'hh'], [10, 19, 'hkko'], [11, 19, 'okko'], [12, 19, 'okko'], [13, 19, 'okko'], [14, 19, 'okko'], [15, 18, 'okko'], [16, 18, 'okko'], [17, 18, 'okko'], ...BASE],
  // recolhida (pulo, tristeza, cochilo)
  stub: [[16, 18, 'hh'], [17, 17, 'okko'], [18, 16, 'ookkko'], [19, 16, 'kkkkko'], [20, 16, 'kkkko'], [21, 16, 'oooo']],
  // arrepiada: grossa, com pontas
  puff: [
    [10, 20, 'hh'],
    [11, 19, 'hkkho'],
    [12, 18, 'hkkkko'],
    [13, 19, 'okkko'],
    [14, 18, 'hkkkko'],
    [15, 19, 'okkko'],
    [16, 18, 'okkkko'],
    [17, 18, 'okkko'],
    [18, 16, 'oookkko'],
    [19, 16, 'kkkkkko'],
    [20, 16, 'kkkkko'],
    [21, 16, 'ooooo'],
  ],
  // rabinho em "?": q1 com a ponta enrolada para dentro, q2 com a ponta solta
  // no espreguiçar: sai do traseiro, lá em cima
  stretch: [[0, 16, 'hh'], [1, 15, 'hkko'], [2, 15, 'hkko'], [3, 15, 'kkko']],
  stretchLean: [[0, 17, 'hh'], [1, 16, 'hkko'], [2, 15, 'hkko'], [3, 15, 'kkko']],
};

// ---------- patas levantadas ----------
const ARM_LOW = [[12, 1, 'hh'], [13, 0, 'hkko'], [14, 0, 'okko'], [15, 1, 'okkk'], [16, 2, 'okk'], [17, 3, 'o']];
const ARM_HIGH = [[10, 1, 'hh'], [11, 0, 'hkko'], [12, 0, 'okko'], [13, 1, 'okko'], [14, 1, 'okkk'], [15, 2, 'okk'], [16, 3, 'ok'], [17, 3, 'o']];
const PAW = {
  waveA: ARM_LOW,
  waveB: ARM_HIGH,
  both: [...ARM_HIGH, ...mirror(ARM_HIGH)],
  right: mirror(ARM_HIGH),
  chest: [[15, 6, 'oooo'], [16, 6, 'okko'], [17, 6, 'okko']],
  mouth: [[11, 5, 'oooo'], [12, 5, 'okko'], [13, 5, 'okko'], [14, 5, 'okko'], [15, 5, 'okko'], [16, 5, 'okko'], [17, 5, 'okko']],
  mouthLow: [[12, 5, 'oooo'], [13, 5, 'okko'], [14, 5, 'okko'], [15, 5, 'okko'], [16, 5, 'okko'], [17, 5, 'okko']],
};

// ---------- efeitos ----------
const Z = (r, c) => [[r, c, 'yyyy'], [r + 1, c + 2, 'y'], [r + 2, c + 1, 'y'], [r + 3, c, 'yyyy']];
const z = (r, c) => [[r, c, 'yy'], [r + 1, c + 1, 'y'], [r + 2, c + 1, 'yy']];
const FX = {
  sparkBig: [[1, 21, 'y'], [2, 20, 'ywy'], [3, 21, 'y']],
  sparkSmall: [[2, 21, 'w']],
  mark: [[0, 21, 'yy'], [1, 21, 'yy'], [2, 21, 'yy'], [3, 21, 'yy'], [5, 21, 'yy']],
  markDim: [[0, 21, 'aa'], [1, 21, 'aa'], [2, 21, 'aa'], [3, 21, 'aa'], [5, 21, 'aa']],
  joyA: [[1, 21, 'y'], [2, 20, 'ywy'], [3, 21, 'y'], [4, 0, 'w']],
  joyB: [[2, 21, 'w'], [3, 0, 'y'], [4, 0, 'y']],
  burstA: [[0, 22, 'y'], [1, 21, 'ywy'], [2, 22, 'y'], [1, 0, 'y'], [2, 0, 'wy'], [3, 0, 'y'], [5, 22, 'w']],
  burstB: [[1, 22, 'w'], [2, 0, 'w'], [4, 22, 'y'], [5, 21, 'ywy'], [6, 22, 'y'], [0, 2, 'y']],
  noteR: [[0, 21, 'yy'], [1, 21, 'yy'], [2, 21, 'y'], [3, 20, 'yy'], [4, 20, 'yy']],
  noteL: [[0, 1, 'yy'], [1, 1, 'yy'], [2, 1, 'y'], [3, 0, 'yy'], [4, 0, 'yy']],
  heart: [[1, 20, 'p.p'], [2, 20, 'ppp'], [3, 21, 'p']],
  question: [[0, 20, 'yy'], [1, 22, 'y'], [2, 21, 'y'], [4, 21, 'y']],
  zzA: [...Z(5, 16), ...z(1, 21)],
  zzB: Z(4, 17),
  zzC: z(6, 18),
  zSmall: z(2, 21),
  dustLand: [[21, 0, 'O'], [22, 0, 'oO'], [21, 22, 'O'], [22, 21, 'Oo']],
};
// Sombra no chão (linha 23): larga sentado, menor no ar.
const SHADOW = {
  sit: [[23, 3, 'vuuuuuuuuuuuuuuuuuv']],
  air: [[23, 5, 'vuuuuuuuuuuuuuv']],
  high: [[23, 7, 'vuuuuuuuuuv']],
  wide: [[23, 1, 'vuuuuuuuuuuuuuuuuuuuuv']],
};

module.exports = { N, E, COL, MIX, rows, mirror, EARS, FACE, MOUTH, EYES, SIT, SIT_BREATH, FLUFF, HEAD_FLUFF, SQUAT, LOAF, STRETCH, SWAY, BASE, TAIL, PAW, FX, SHADOW };
