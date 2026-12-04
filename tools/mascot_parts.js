// Breu's 24x24 pixel art: palette and hand-drawn parts (ears, face, eyes, bodies,
// tails, paws, effects, and profile frames). The frames are assembled by
// tools/mascot_pixel.js; this file is data only. Each part is a list of patches
// [row, column, text], where '.' draws nothing.
//
// Light from above and to the left: `h` is the lit outline (top of the head, ears, and
// tail), `o` is the outline in shadow. The body is nearly the same color as the overlay panel;
// the outline gives it volume.
const N = 24;
const E = '.'.repeat(N);

// Colors with 8 digits are semitransparent (half a pixel over any background).
const COL = {
  o: '#3a4152', // outline
  h: '#5d6884', // lit outline
  k: '#14161c', // body
  s: '#262b38', // inner line; also the midtone between outline and body
  y: '#f2c14e', // eyes and effects
  a: '#c8902f', // eye shadow, closed eye
  b: '#836b35', // midtone between eye and body (half-pixel eyelid and pupil)
  w: '#fff1c2', // highlight
  p: '#e88aa2', // nose, cheeks, tongue
  q: '#a85f78', // inside the ear and mouth
  O: '#3a415280', // half a pixel of outline
  H: '#5d688480', // half a pixel of lit outline
  u: '#00000052', // shadow on the ground
  v: '#00000029', // shadow tip
};
// Half a pixel between two neighbors (intermediate frames at half-pixel offsets): only pairs the
// drawing uses; a new pair fails in the generator instead of inventing a color.
const MIX = { '.o': 'O', '.h': 'H', ko: 's', hk: 'o', ho: 'o', ks: 's', os: 'o', hs: 'o', '.O': '.', '.H': '.' };

const rows = (list, r0 = 0) =>
  list.map((text, i) => {
    if (text.length !== N) throw new Error(`linha ${r0 + i} com ${text.length} colunas: ${text}`);
    return [r0 + i, 0, text];
  });
// Mirrors about the head axis (between columns 9 and 10).
const mirror = (patches) => patches.map(([r, c, s]) => [r, 19 - (c + s.length - 1), [...s].reverse().join('')]);

// ---------- front-facing head (rows 2-13): ears + face ----------
const EARS = {
  idle: rows(['....h..........h........', '...hkh........hko.......', '..hkqkh......hkqko......', '..hkqkkhhhhhhkkqko......'], 2),
  // upright and closer together (alert, tip)
  up: rows(['.....h........h.........', '....hkh......hko........', '...hkqkh....hkqko.......', '..hkkqkkhhhhkkqkko......'], 2),
  // right ear bent (ear twitch); `twitchL` is the other ear
  twitch: rows(['....h...................', '...hkh..........hh......', '..hkqkh......hhhkko.....', '..hkqkkhhhhhhkkqko......'], 2),
  twitchL: rows(['...............h........', '...hh.........hko.......', '..hkkhhh.....hkqko......', '..hkqkkhhhhhhkkqko......'], 2),
  // drooping (sad, sleepy): the same two tips, 1 px lower and turned outward; the
  // head does not change shape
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
  // open mouth: with the nose, a 2x2 pink block (the head outline does not change)
  yawnOpen: [[12, 8, 'kppk']],
  tongue: [[12, 8, 'kpkk']],
  smile: [[12, 8, 'skks']],
};
// 3x3 eyes in rows 8-10 (columns 5-7 and 12-14): highlight at the upper left, shadow at the lower right.
const eyes = (l, r = l, r0 = 8) => [...l.map((s, i) => [r0 + i, 5, s]), ...r.map((s, i) => [r0 + i, 12, s])];
const OPEN = ['wyy', 'yky', 'yya'];
const JOY = ['kyk', 'yky', 'kkk'];
const BLUSH = [
  [11, 3, 'pp'],
  [11, 15, 'pp'],
];
const EYES = {
  open: eyes(OPEN),
  // eyelid descending: one-third (half a pixel in the top row), two-thirds, closed
  lid1: eyes(['bbb', 'yky', 'yya']),
  lid2: eyes(['kkk', 'bbb', 'yya']),
  shut: eyes(['kkk', 'kkk', 'aaa']),
  half: eyes(['kkk', 'yyy', 'yya']),
  wide: [[7, 5, 'yyy'], [7, 12, 'yyy'], ...eyes(['wyy', 'yky', 'yya'])],
  lookL: eyes(['wyy', 'kyy', 'yya']),
  lookR: eyes(['wyy', 'yyk', 'yya']),
  lookL1: eyes(['wyy', 'bby', 'yya']), // pupil at a half-pixel offset
  lookR1: eyes(['wyy', 'ybb', 'yya']),
  lookU: eyes(['wyy', 'yky', 'yyy', 'yya'], undefined, 7),
  joy: [...eyes(JOY), ...BLUSH],
  wink: [...eyes(JOY, OPEN), ...BLUSH],
  // sad: closed and curved downward
  sad: eyes(['kkk', 'yky', 'kyk']),
};

// ---------- bodies (rows 13-22) ----------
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
// Breathing: the sides (rows 15-17) expand by 1 px each.
const SIT_BREATH = [...SIT, [15, 4, 'okkkkkkkkkko'], [16, 3, 'okkkkkkkkkkkko'], [17, 3, 'okkkkkkkkkkkko']];
// Bristling: tufts of fur along the outline.
const FLUFF = [...SIT, [15, 4, 'o'], [17, 3, 'o'], [19, 2, 'o'], [15, 15, 'o'], [21, 2, 'o']];
const HEAD_FLUFF = [
  [7, 0, 'h'],
  [9, 0, 'o'],
  [5, 1, 'h'],
  [8, 19, 'o'],
];
// Crouching (before the jump, on landing): lower and wider.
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
// Loaf: low, wide body, paws tucked away, tail tip visible on the right.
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
// Stretching: rear raised behind the head; front paws stretched along the ground.
const STRETCH = [
  ...rows(['......oooooooo..........', '....ookkkkkkkkoo........', '...okkkkkkkkkkkko.......', '...okkkkkkkkkkkko.......', '...okkkkkkkkkkkko.......', '...okkkkkkkkkkkko.......'], 3),
  ...rows(['..okkkskkkkkkskkko......', '..okkkskkookkskkko......', '..okkkskokkokskkko......', '...oooooooooooooo.......'], 19),
];

// ---------- tails (to the right of the body) ----------
const BASE = [
  [18, 16, 'oookko'],
  [19, 16, 'kkkkko'],
  [20, 16, 'kkkko'],
  [21, 16, 'oooo'],
];
// Upper part of the resting tail (rows 13-17): the part that swings.
const SWAY = [
  [13, 20, 'h'],
  [14, 19, 'hko'],
  [15, 19, 'hkko'],
  [16, 18, 'hkko'],
  [17, 18, 'okko'],
];
// Upright, wrapping around the outside of the cheek.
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
  // 1 px lower (the tip rises and falls in the tip loop)
  upLow: [[7, 21, 'h'], [8, 20, 'hko'], ...UP.slice(3), ...BASE],
  // upright and shorter (alert): tense, without a curve
  upShort: [[9, 20, 'hh'], [10, 19, 'hkko'], [11, 19, 'okko'], [12, 19, 'okko'], [13, 19, 'okko'], [14, 19, 'okko'], [15, 18, 'okko'], [16, 18, 'okko'], [17, 18, 'okko'], ...BASE],
  // tucked in (jump, sadness, nap)
  stub: [[16, 18, 'hh'], [17, 17, 'okko'], [18, 16, 'ookkko'], [19, 16, 'kkkkko'], [20, 16, 'kkkko'], [21, 16, 'oooo']],
  // bristling: thick, with pointed tufts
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
  // "?"-shaped tail: q1 with the tip curled inward, q2 with the tip loose
  // during the stretch: emerges from the raised rear
  stretch: [[0, 16, 'hh'], [1, 15, 'hkko'], [2, 15, 'hkko'], [3, 15, 'kkko']],
  stretchLean: [[0, 17, 'hh'], [1, 16, 'hkko'], [2, 15, 'hkko'], [3, 15, 'kkko']],
};

// ---------- raised paws ----------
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

// ---------- effects ----------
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
// Shadow on the ground (row 23): wide when seated, smaller in the air.
const SHADOW = {
  sit: [[23, 3, 'vuuuuuuuuuuuuuuuuuv']],
  air: [[23, 5, 'vuuuuuuuuuuuuuv']],
  high: [[23, 7, 'vuuuuuuuuuv']],
  wide: [[23, 1, 'vuuuuuuuuuuuuuuuuuuuuv']],
};

module.exports = { N, E, COL, MIX, rows, mirror, EARS, FACE, MOUTH, EYES, SIT, SIT_BREATH, FLUFF, HEAD_FLUFF, SQUAT, LOAF, STRETCH, SWAY, BASE, TAIL, PAW, FX, SHADOW };
