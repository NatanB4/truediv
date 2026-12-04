// Breu's movement: gestures (`[frame, ms]`), state loops, and schedules. Data only;
// tools/mascot_pixel.js writes frames.json.
//
// "Easing" in a frame animation comes from the duration of each frame: the intermediate frames
// pass quickly (50 to 90 ms) and the extremes hold (200 ms or longer). Every large gesture has
// anticipation (crouch before jumping) and settling (cushion the landing).
const rep = (n, steps) => Array.from({ length: n }, () => steps).flat();

// Tail swing to one side: the base leads and the tip follows; the reverse happens on the way back.
const swishRight = [
  ['tail-r1', 70],
  ['tail-r2', 60],
  ['idle-tail-1', 260],
  ['tail-r3', 80],
  ['tail-r4', 70],
];
const swishLeft = [
  ['tail-l1', 70],
  ['tail-l2', 60],
  ['idle-tail-2', 260],
  ['tail-l3', 80],
  ['tail-l4', 70],
];
const STRETCH = [
  ['crouch', 160],
  ['stretch-1', 200],
  ['stretch-2', 720],
  ['stretch-1', 220],
  ['crouch', 160],
];
const gestures = {
  // --- micro: small and frequent, only when Breu is still in the Hideout (`microSchedule`) ---
  'tail-sway': { kind: 'micro', steps: [...swishRight, ['idle', 60], ...swishLeft] },
  'tail-sway-r': { kind: 'micro', steps: swishRight },
  'tail-sway-l': { kind: 'micro', steps: swishLeft },
  'tail-flick': {
    kind: 'micro',
    steps: [
      ['tail-flick-1', 60],
      ['tail-flick-2', 110],
      ['tail-flick-1', 70],
      ['idle', 150],
      ['tail-flick-1', 60],
      ['tail-flick-2', 90],
      ['tail-flick-1', 70],
    ],
  },
  breath: {
    kind: 'micro',
    steps: [
      ['idle-breath-1', 220],
      ['idle-breath', 1100],
      ['idle-breath-1', 260],
    ],
  },
  // --- idle gestures: rare (`idleSchedule`) ---
  ear: {
    kind: 'idle',
    steps: [
      ['ear-1', 80],
      ['idle', 90],
      ['ear-1', 80],
      ['idle', 240],
      ['ear-1', 90],
    ],
  },
  'ear-l': {
    kind: 'idle',
    steps: [
      ['ear-2', 80],
      ['idle', 90],
      ['ear-2', 90],
    ],
  },
  look: {
    kind: 'idle',
    steps: [
      ['look-l1', 50],
      ['look-l', 620],
      ['look-l1', 50],
      ['idle', 160],
      ['look-r1', 50],
      ['look-r', 620],
      ['look-r1', 50],
    ],
  },
  'look-up': { kind: 'idle', steps: [['look-u', 1000]] },
  tilt: {
    kind: 'idle',
    steps: [
      ['tilt-1', 140],
      ['tilt', 1100],
      ['tilt-1', 120],
    ],
  },
  'tail-whip': {
    kind: 'idle',
    steps: rep(3, [
      ['tail-r2', 50],
      ['idle-tail-1', 70],
      ['tail-r4', 50],
      ['tail-l2', 50],
      ['idle-tail-2', 70],
      ['tail-l4', 50],
    ]),
  },
  lick: { kind: 'idle', steps: [['lick-1', 180], ...rep(3, [['lick-2', 200], ['lick-3', 220]]), ['lick-1', 200]] },
  yawn: {
    kind: 'idle',
    steps: [
      ['yawn-1', 220],
      ['yawn-2', 180],
      ['yawn-3', 760],
      ['yawn-2', 180],
      ['yawn-1', 260],
      ['blink', 120],
    ],
  },
  stretch: { kind: 'idle', steps: STRETCH },
  loaf: {
    kind: 'idle',
    steps: [
      ['crouch', 180],
      ['loaf', 3200],
      ['loaf-1', 180],
      ['loaf', 2800],
      ['loaf-1', 420],
      ['loaf', 2200],
      ['crouch', 180],
    ],
  },
  // --- overlay reactions: small, silent, Hideout only ---
  pleased: {
    kind: 'react',
    then: 'idle',
    steps: [
      ['glad-1', 130],
      ['happy', 620],
      ['glad-1', 150],
    ],
  },
  downcast: {
    kind: 'react',
    then: 'idle',
    steps: [
      ['sad-1', 150],
      ['sad', 1100],
      ['sad-1', 160],
      ['blink-2', 60],
      ['blink', 220],
      ['blink-2', 80],
    ],
  },
  watch: { kind: 'react', then: 'idle', steps: [['look-u', 1300]] },
  puzzled: {
    kind: 'react',
    then: 'idle',
    steps: [
      ['tilt-1', 150],
      ['tilt', 1500],
      ['tilt-1', 130],
    ],
  },
  // capture pending (return from the map was not read): the startled alert pose, without speech
  concern: {
    kind: 'react',
    then: 'idle',
    steps: [
      ['alert-hop-0', 70],
      ['alert-hop-1', 110],
      ['alert-hop-2', 140],
      ['alert', 700],
      ['alert-1', 130],
      ['alert', 500],
    ],
  },
  // --- transitions and events ---
  'nod-off': {
    kind: 'transition',
    then: 'sleep',
    steps: [
      ['nod-1', 800],
      ['nod-2', 380],
      ['nod-3', 620],
      ['nod-1', 320],
      ['nod-2', 380],
      ['nod-3', 900],
    ],
  },
  wake: {
    kind: 'transition',
    then: 'idle',
    steps: [
      ['wake-1', 280],
      ['wake-2', 170],
      ['crouch', 130],
    ],
  },
  'tip-wave': {
    kind: 'event',
    then: 'tip',
    steps: [
      ['wave-1', 130],
      ['wave-2', 170],
      ['wave-1', 120],
      ['wave-2', 170],
      ['wave-1', 120],
      ['wave-2', 200],
    ],
  },
  'alert-hop': {
    kind: 'event',
    then: 'alert',
    steps: [
      ['alert-hop-0', 70],
      ['alert-hop-1', 110],
      ['alert-hop-2', 140],
    ],
  },
  jackpot: {
    kind: 'event',
    then: 'happy',
    steps: [
      ['jump-1', 120],
      ['jump-2', 60],
      ['jump-3', 150],
      ['jump-4', 60],
      ['jump-5', 100],
      ['dance-3', 90],
      ...rep(3, [
        ['dance-1', 190],
        ['dance-3', 80],
        ['dance-2', 190],
        ['dance-3', 80],
      ]),
    ],
  },
  loss: {
    kind: 'event',
    then: 'idle',
    steps: [
      ['sad-1', 140],
      ['sad', 1300],
      ['sad-1', 140],
      ['ok', 1600],
    ],
  },
  'session-start': { kind: 'event', then: 'tip', steps: [...STRETCH, ['blink', 90]] },
};

// State loops. `idle` has no loop: stays on the resting frame and the `micro` schedule moves the
// tail and breathes every so often, with no fixed rhythm.
const loops = {
  tip: {
    steps: [
      ['tip', 520],
      ['tip-tail-1', 480],
    ],
  },
  alert: {
    once: true,
    steps: [
      ['alert', 160],
      ['alert-1', 130],
      ['alert', 160],
      ['alert-1', 130],
    ],
  },
  happy: {
    steps: [
      ['happy', 260],
      ['happy-1', 240],
    ],
  },
  sleep: {
    steps: [
      ['sleep', 1000],
      ['sleep-2', 600],
      ['sleep-1', 1000],
      ['sleep-2', 600],
    ],
  },
};

// Idle gestures: one every 20-45 s, without repeating the last.
const idleSchedule = {
  minMs: 20000,
  maxMs: 45000,
  noRepeat: true,
  weights: { ear: 18, look: 16, 'ear-l': 10, tilt: 10, lick: 9, 'look-up': 8, 'tail-whip': 8, yawn: 8, loaf: 7, stretch: 6 },
};
// Micro gestures: one every 4-10 s, with the subtlest (breathing) most common. Most of the time
// Breu actually stays still.
const microSchedule = {
  minMs: 4000,
  maxMs: 10000,
  noRepeat: false,
  weights: { breath: 34, 'tail-flick': 20, 'tail-sway': 18, 'tail-sway-r': 14, 'tail-sway-l': 14 },
};
// Blinking: eyelids over the frame (blink-eyes.png; stage 0 = eye open), every 3-7.5 s
// (4.5-9 s on the map). Usually a single blink, sometimes two in a row or a slow cat blink.
const blink = {
  minMs: 3200,
  maxMs: 7500,
  calmMinMs: 4500,
  calmMaxMs: 9000,
  kinds: {
    single: {
      weight: 72,
      steps: [
        [1, 40],
        [2, 40],
        [3, 70],
        [2, 45],
        [1, 45],
      ],
    },
    double: {
      weight: 18,
      steps: [
        [1, 35],
        [2, 35],
        [3, 60],
        [2, 40],
        [0, 90],
        [2, 35],
        [3, 60],
        [2, 40],
        [1, 40],
      ],
    },
    slow: {
      weight: 10,
      steps: [
        [1, 90],
        [2, 110],
        [3, 420],
        [2, 140],
        [1, 120],
      ],
    },
  },
};

module.exports = { gestures, loops, idleSchedule, microSchedule, blink };
