// Generates Breu's pixel art (24x24) from hand-drawn parts in tools/mascot_parts.js.
// Usage: node tools/mascot_pixel.js [output-directory] [--dump frames.json]
// Output: one SVG per frame (to check the art), sprite.png (all frames in a horizontal
// strip, one art pixel per image pixel), blink-eyes.png (eyelids in three
// stages), and frames.json (frame order, gestures, loops, and schedules from
// tools/mascot_moves.js).
// Rule: always add new frames at the END of `frames` to preserve sprite indices.
const fs = require('fs');
const path = require('path');
const zlib = require('zlib');
const P = require('./mascot_parts.js');
const moves = require('./mascot_moves.js');
const sleepFrames = require('./mascot_sleep.js');

const args = process.argv.slice(2);
const dumpAt = args.indexOf('--dump');
const dumpFile = dumpAt >= 0 ? args.splice(dumpAt, 2)[1] : null;
const out = args[0] || path.join(__dirname, '..', 'overlay', 'src', 'assets', 'mascot');

const { N, E, COL, MIX, EARS, FACE, MOUTH, EYES, TAIL, PAW, FX, SHADOW } = P;
const blank = () => Array.from({ length: N }, () => E.split(''));
// patch: [row, column, text]; '.' draws nothing. A pixel outside the grid is a drawing error.
function put(g, patches, dx = 0, dy = 0) {
  for (const [r, c, s] of patches)
    [...s].forEach((ch, i) => {
      if (ch === '.') return;
      const y = r + dy;
      const x = c + i + dx;
      if (x < 0 || x >= N || y < 0 || y >= N) throw new Error(`pixel fora da grade: ${y},${x}`);
      g[y][x] = ch;
    });
  return g;
}
const layer = (patches, dx, dy) => put(blank(), patches, dx, dy);
const toPatches = (g) => g.map((row, r) => [r, 0, row.join('')]);
const merge = (...gs) => {
  const g = blank();
  for (const l of gs) for (let r = 0; r < N; r++) for (let c = 0; c < N; c++) if (l[r][c] !== '.') g[r][c] = l[r][c];
  return g;
};
// Half a pixel sideways in rows r0..r1: each new pixel is half of each of two neighbors.
function mix(a, b) {
  if (a === b) return a;
  const key = [a, b].sort().join('');
  if (!(key in MIX)) throw new Error(`meio pixel sem cor definida: ${a} + ${b}`);
  return MIX[key];
}
function nudge(g, r0, r1, dx) {
  const n = g.map((row) => [...row]);
  const whole = Math.trunc(dx);
  const half = dx - whole;
  for (let r = r0; r <= r1; r++) {
    const at = (c) => g[r][c - whole] ?? '.';
    for (let c = 0; c < N; c++) n[r][c] = half > 0 ? mix(at(c - 1), at(c)) : half < 0 ? mix(at(c), at(c + 1)) : at(c);
  }
  return n;
}
// Sides half a pixel outward in rows r0..r1: left half moves left and
// right half moves right (breathing).
function bulge(g, r0, r1) {
  const n = g.map((row) => [...row]);
  for (let r = r0; r <= r1; r++) for (let c = 0; c < N; c++) n[r][c] = c < N / 2 - 2 ? mix(g[r][c], g[r][c + 1] ?? '.') : mix(g[r][c - 1] ?? '.', g[r][c]);
  return n;
}
// Resting tail with the upper portion shifted: `low` in rows 16-17 and `tip` in 13-15
// (the tip lags behind the base by half a pixel so it does not look like a windshield wiper).
function sway(low, tip = low) {
  let g = layer(P.SWAY);
  g = nudge(g, 16, 17, low);
  g = nudge(g, 13, 15, tip);
  return toPatches(merge(g, layer(P.BASE)));
}

// ---------- assembling the seated cat ----------
// o: { ears, eyes, mouth, body, tail, paw, fx, shadow, headDx, headDy, shear, hop, fluff }
function sit(o = {}) {
  const hdx = o.headDx || 0;
  const hdy = o.headDy || 0;
  const hop = -(o.hop || 0);
  const head = put(blank(), [...EARS[o.ears || 'idle'], ...FACE, ...(o.mouth ? MOUTH[o.mouth] : []), ...(o.fluff ? P.HEAD_FLUFF : [])]);
  const eye = layer(EYES[o.eyes || 'open']);
  // Tilted head: top (ears and forehead) 1 px to the side.
  if (o.shear)
    for (const g of [head, eye])
      for (let r = 0; r < 8; r++) {
        g[r].pop();
        g[r].unshift('.');
      }
  const move = (g) => layer(toPatches(g), hdx, hdy + hop);
  const body = o.body || (o.fluff ? P.FLUFF : P.SIT);
  const tail = typeof o.tail === 'string' ? TAIL[o.tail] : o.tail === undefined ? TAIL.mid : o.tail;
  const layers = [['shadow', layer(SHADOW[o.shadow || (o.hop > 1 ? 'high' : o.hop ? 'air' : 'sit')])]];
  layers.push(['cat', merge(layer(body, 0, hop), move(head))]);
  if (tail) layers.push(['tail', layer(tail, 0, hop)]);
  layers.push(['eyes', move(eye)]);
  if (o.paw) layers.push(['paw', layer(PAW[o.paw], 0, hop)]);
  if (o.fx) layers.push(['fx', layer(FX[o.fx])]);
  return layers;
}
const loaf = (eyesName) => sit({ body: P.LOAF, tail: null, headDy: 4, eyes: eyesName, shadow: 'wide' });
const stretch = (eyesName, tail, mouth) => sit({ body: P.STRETCH, tail: TAIL[tail], headDy: 5, eyes: eyesName, mouth, shadow: 'wide' });
const sleep = sleepFrames({ layer, put, rows: P.rows, FX, SHADOW });

// ---------- frames (order is the sprite index; only append at the end) ----------
const frames = {
  idle: sit(),
  'idle-tail-1': sit({ tail: sway(1) }),
  'idle-tail-2': sit({ tail: sway(-1) }),
  blink: sit({ eyes: 'shut' }),
  tip: sit({ ears: 'up', tail: 'up', fx: 'sparkBig' }),
  'tip-tail-1': sit({ ears: 'up', tail: 'upLow', fx: 'sparkSmall' }),
  alert: sit({ ears: 'up', tail: 'upShort', eyes: 'wide', fx: 'mark' }),
  'alert-1': sit({ ears: 'up', tail: 'upShort', eyes: 'wide', fx: 'markDim' }),
  sleep: sleep('zzA', 0),
  'sleep-1': sleep('zzB', 1),
  happy: sit({ tail: 'up', eyes: 'joy', mouth: 'smile', fx: 'joyA' }),
  'happy-1': sit({ tail: 'up', eyes: 'joy', mouth: 'smile', fx: 'joyB', hop: 1 }),
  // --- gestures ---
  'ear-1': sit({ ears: 'twitch' }),
  'look-l': sit({ eyes: 'lookL' }),
  'look-r': sit({ eyes: 'lookR' }),
  tilt: sit({ shear: true, fx: 'question' }),
  'yawn-1': sit({ eyes: 'half' }),
  'yawn-2': sit({ eyes: 'shut', mouth: 'yawnSmall' }),
  'yawn-3': sit({ eyes: 'shut', mouth: 'yawnOpen', headDy: -1 }),
  crouch: sit({ headDy: 2 }),
  'stretch-1': stretch('half', 'stretch'),
  'stretch-2': stretch('shut', 'stretchLean', 'yawnSmall'),
  'lick-1': sit({ paw: 'chest', eyes: 'half' }),
  'lick-2': sit({ paw: 'mouth', eyes: 'shut', mouth: 'tongue' }),
  'lick-3': sit({ paw: 'mouthLow', eyes: 'shut' }),
  loaf: loaf('open'),
  'loaf-1': loaf('shut'),
  'nod-1': sit({ eyes: 'half', tail: 'stub' }),
  'nod-2': sit({ eyes: 'shut', headDy: 1, tail: 'stub' }),
  'nod-3': sit({ eyes: 'shut', headDy: 2, tail: 'stub', fx: 'zSmall' }),
  'wave-1': sit({ ears: 'up', tail: 'up', paw: 'waveA', fx: 'sparkBig' }),
  'wave-2': sit({ ears: 'up', tail: 'up', paw: 'waveB', fx: 'sparkSmall' }),
  'alert-hop-1': sit({ ears: 'up', tail: 'puff', eyes: 'wide', fluff: true, hop: 2, fx: 'mark' }),
  'alert-hop-2': sit({ ears: 'up', tail: 'puff', eyes: 'wide', fluff: true, fx: 'mark' }),
  'jump-1': sit({ eyes: 'joy', headDy: 3, body: P.SQUAT, tail: 'stub', shadow: 'wide' }),
  'jump-2': sit({ eyes: 'joy', tail: 'stub', paw: 'both', hop: 1, fx: 'joyB' }),
  'jump-3': sit({ eyes: 'joy', mouth: 'smile', tail: 'stub', paw: 'both', hop: 2, fx: 'burstA' }),
  'jump-4': sit({ eyes: 'joy', mouth: 'smile', tail: 'stub', paw: 'both', hop: 1, fx: 'burstB' }),
  'dance-1': sit({ eyes: 'joy', mouth: 'smile', tail: sway(-1), paw: 'waveB', headDx: -1, fx: 'noteR' }),
  'dance-2': sit({ eyes: 'joy', mouth: 'smile', tail: sway(1), paw: 'right', headDx: 1, fx: 'noteL' }),
  sad: sit({ ears: 'droop', eyes: 'sad', tail: 'stub', headDy: 1 }),
  ok: sit({ eyes: 'wink', mouth: 'smile', paw: 'chest', fx: 'heart' }),
  'wake-1': sleep(null, 0, true),
  // --- intermediate frames (Breu v2) ---
  'blink-1': sit({ eyes: 'lid1' }),
  'blink-2': sit({ eyes: 'lid2' }),
  // tail: base leads and tip follows (r = right, l = left)
  'tail-r1': sit({ tail: sway(0.5, 0) }),
  'tail-r2': sit({ tail: sway(1, 0.5) }),
  'tail-r3': sit({ tail: sway(0.5, 1) }),
  'tail-r4': sit({ tail: sway(0, 0.5) }),
  'tail-l1': sit({ tail: sway(-0.5, 0) }),
  'tail-l2': sit({ tail: sway(-1, -0.5) }),
  'tail-l3': sit({ tail: sway(-0.5, -1) }),
  'tail-l4': sit({ tail: sway(0, -0.5) }),
  // just the very tip
  'tail-flick-1': sit({ tail: sway(0, 0.5) }),
  'tail-flick-2': sit({ tail: sway(0, 1) }),
  'idle-breath-1': sit({ body: toPatches(bulge(layer(P.SIT), 15, 17)) }),
  'idle-breath': sit({ body: P.SIT_BREATH }),
  'ear-2': sit({ ears: 'twitchL' }),
  'look-l1': sit({ eyes: 'lookL1' }),
  'look-r1': sit({ eyes: 'lookR1' }),
  'look-u': sit({ eyes: 'lookU', ears: 'up' }),
  'tilt-1': sit({ shear: true }),
  'glad-1': sit({ eyes: 'joy', mouth: 'smile' }),
  'sad-1': sit({ ears: 'droop', eyes: 'half' }),
  'jump-5': sit({ eyes: 'joy', mouth: 'smile', headDy: 3, body: P.SQUAT, tail: 'stub', paw: null, shadow: 'wide', fx: 'dustLand' }),
  'dance-3': sit({ eyes: 'joy', mouth: 'smile', paw: 'both', fx: 'sparkSmall' }),
  'alert-hop-0': sit({ ears: 'up', eyes: 'wide', headDy: 2, body: P.SQUAT, tail: 'stub', shadow: 'wide' }),
  'wake-2': sit({ eyes: 'half', headDy: 2, ears: 'droop' }),
  'sleep-2': sleep('zzC', 0.5),
};
// Eyelids over any frame with open eyes in the default position: one-third, two-thirds, closed.
const blinkStages = ['lid1', 'lid2', 'shut'];
// Frames that can have blinking eyelids overlaid (head in position, eyes open).
const blinkFrames = ['idle', 'idle-tail-1', 'idle-tail-2', 'tip', 'tip-tail-1', 'tail-r1', 'tail-r2', 'tail-r3', 'tail-r4', 'tail-l1', 'tail-l2', 'tail-l3', 'tail-l4', 'tail-flick-1', 'tail-flick-2', 'idle-breath-1', 'idle-breath'];

// ---------- output ----------
function rects(g, dx = 0) {
  const by = {};
  for (let r = 0; r < N; r++)
    for (let c = 0; c < N; ) {
      const ch = g[r][c];
      if (ch === '.') {
        c++;
        continue;
      }
      let e = c;
      while (e < N && g[r][e] === ch) e++;
      (by[ch] ||= []).push({ x: c, y: r, w: e - c, h: 1 });
      c = e;
    }
  return Object.entries(by)
    .map(([ch, a]) => {
      const m = [];
      for (const q of a) {
        const p = m.find((p) => p.x === q.x && p.w === q.w && p.y + p.h === q.y);
        if (p) p.h++;
        else m.push(q);
      }
      if (!COL[ch]) throw new Error(`cor desconhecida: ${ch}`);
      // #rrggbbaa: transparency goes in fill-opacity (half a pixel over any background).
      const alpha = COL[ch].length === 9 ? ` fill-opacity="${(parseInt(COL[ch].slice(7), 16) / 255).toFixed(2)}"` : '';
      return `<g fill="${COL[ch].slice(0, 7)}"${alpha}>${m.map((p) => `<rect x="${p.x + dx}" y="${p.y}" width="${p.w}" height="${p.h}"/>`).join('')}</g>`;
    })
    .join('');
}
const flat = (layers) => merge(...layers.map(([, g]) => g));

// RGBA PNG of a row of grids side by side. The app paints the sprite at each frame change:
// a small bitmap costs much less than redrawing thousands of rectangles in an SVG.
const CRC = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
const crc32 = (buffer) => {
  let c = 0xffffffff;
  for (const byte of buffer) c = CRC[(c ^ byte) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
};
function png(grids) {
  const width = N * grids.length;
  const raw = Buffer.alloc((width * 4 + 1) * N); // each row starts with the filter byte (0)
  grids.forEach((g, i) => {
    for (let r = 0; r < N; r++)
      for (let c = 0; c < N; c++) {
        const ch = g[r][c];
        if (ch === '.') continue;
        if (!COL[ch]) throw new Error(`cor desconhecida: ${ch}`);
        const hex = COL[ch].length === 9 ? COL[ch] : COL[ch] + 'ff';
        raw.writeUInt32BE(parseInt(hex.slice(1), 16), r * (width * 4 + 1) + 1 + (i * N + c) * 4);
      }
  });
  const chunk = (type, data) => {
    const body = Buffer.concat([Buffer.from(type), data]);
    const frame = Buffer.alloc(8 + body.length);
    frame.writeUInt32BE(data.length, 0);
    body.copy(frame, 4);
    frame.writeUInt32BE(crc32(body), 4 + body.length);
    return frame;
  };
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(N, 4);
  header.set([8, 6, 0, 0, 0], 8); // 8 bits per channel, RGBA
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', header), chunk('IDAT', zlib.deflateSync(raw, { level: 9 })), chunk('IEND', Buffer.alloc(0))]);
}
const svg = (w, body) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${N}" shape-rendering="crispEdges">\n${body}\n</svg>\n`;

const names = Object.keys(frames);
const { gestures, loops, idleSchedule, microSchedule, blink } = moves;
const known = (f, where) => {
  if (!frames[f]) throw new Error(`${where} usa quadro desconhecido: ${f}`);
};
for (const [name, g] of Object.entries(gestures)) for (const [f, ms] of g.steps) if ((known(f, `gesto ${name}`), !(ms > 0))) throw new Error(`gesto ${name}: tempo inválido`);
for (const [name, l] of Object.entries(loops)) for (const [f, ms] of l.steps) if ((known(f, `laço ${name}`), !(ms > 0))) throw new Error(`laço ${name}: tempo inválido`);
for (const [schedule, kind] of [
  [idleSchedule, 'idle'],
  [microSchedule, 'micro'],
]) {
  const total = Object.values(schedule.weights).reduce((a, b) => a + b, 0);
  if (total !== 100) throw new Error(`pesos da agenda ${kind} somam ${total}`);
  for (const k of Object.keys(schedule.weights)) if (gestures[k]?.kind !== kind) throw new Error(`agenda ${kind} usa gesto de outro tipo: ${k}`);
}
for (const f of blinkFrames) known(f, 'lista');

for (const [name, layers] of Object.entries(frames)) fs.writeFileSync(path.join(out, name + '.svg'), svg(N, layers.map(([id, g]) => `<g id="${id}">${rects(g)}</g>`).join('\n')));
fs.writeFileSync(path.join(out, 'sprite.png'), png(names.map((n) => flat(frames[n]))));
fs.writeFileSync(path.join(out, 'blink-eyes.png'), png(blinkStages.map((stage) => layer(EYES[stage]))));
fs.writeFileSync(
  path.join(out, 'frames.json'),
  JSON.stringify({ size: N, frames: names, blinkFrames, blinkStages: blinkStages.length, gestures, loops, idleSchedule, microSchedule, blink }, null, 2) + '\n',
);
if (dumpFile) fs.writeFileSync(dumpFile, JSON.stringify({ colors: COL, grids: Object.fromEntries(names.map((n) => [n, flat(frames[n]).map((r) => r.join(''))])), gestures }));
console.log(`${names.length} quadros: ` + names.map((n, i) => i + ':' + n).join(' '));
