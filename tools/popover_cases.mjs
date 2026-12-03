// Casos importados por tools/quotes_test.mjs: onde o popover do ⓘ abre (overlay/src/dashboard/popoverPlace.js).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { placePopover } from '../overlay/src/dashboard/popoverPlace.js';

const SMALL = { width: 853, height: 480 };
const LARGE = { width: 1280, height: 780 };
const SIZE = { width: 280, height: 300 };
const rect = (left, top, width, height) => ({
  left,
  top,
  right: left + width,
  bottom: top + height,
});
const inside = (spot, size, view) => spot.left >= 8 && spot.top >= 8 && spot.left + size.width <= view.width - 8 && spot.top + size.height <= view.height - 8;
const covers = (spot, size, r) => spot.left < r.right && spot.left + size.width > r.left && spot.top < r.bottom && spot.top + size.height > r.top;

test('popover do ⓘ: o cartão e o recibo abrem dentro da janela, sem tapar o número nem o botão', () => {
  const scenes = [
    ['cartão em 853×480', SMALL, rect(62, 100, 24, 24), rect(16, 88, 218, 116)],
    ['cartão em 1280×780', LARGE, rect(62, 100, 24, 24), rect(16, 88, 340, 112)],
    ['recibo em 853×480', SMALL, rect(266, 124, 24, 24), rect(226, 146, 180, 28)],
    ['recibo em 853×480, número curto', SMALL, rect(266, 124, 24, 24), rect(226, 146, 50, 28)],
    ['recibo em 1280×780', LARGE, rect(480, 150, 24, 24), rect(440, 172, 180, 28)],
    ['cartão à direita da janela', SMALL, rect(640, 100, 24, 24), rect(600, 88, 240, 116)],
  ];
  for (const [name, view, box, keep] of scenes) {
    const spot = placePopover({ box, size: SIZE, view, keep });
    assert.ok(inside(spot, SIZE, view), `${name}: dentro da janela (${JSON.stringify(spot)})`);
    assert.ok(!covers(spot, SIZE, keep) && !covers(spot, SIZE, box), `${name}: não tapa (${JSON.stringify(spot)})`);
  }
});

test('popover do ⓘ: sem número a guardar, ou sem lugar livre, fica junto do botão', () => {
  const box = rect(62, 100, 24, 24);
  assert.deepEqual(placePopover({ box, size: SIZE, view: SMALL }), {
    left: 8,
    top: 130,
  });
  assert.deepEqual(placePopover({ box: rect(800, 440, 24, 24), size: SIZE, view: SMALL }), { left: 565, top: 134 }, 'sem espaço abaixo: acima');
  assert.deepEqual(
    placePopover({
      box,
      size: SIZE,
      view: SMALL,
      keep: rect(16, 88, 821, 300),
    }),
    { left: 8, top: 130 },
    'nada cabe',
  );
  assert.deepEqual(
    placePopover({
      box,
      size: SIZE,
      view: LARGE,
      keep: rect(700, 600, 50, 50),
    }),
    { left: 8, top: 130 },
    'o de sempre já não tapa',
  );
});
