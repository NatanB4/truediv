// Overlay size and position (overlay/electron/overlay-placement.cjs and screen-fit.cjs), with the real main.cjs and fake
// displays: modes, corners, two monitors, 125% and 150%, window larger than the display. Imported by window_controls_test.mjs.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { mock, test } from 'node:test';
import { CORNERS, LEFT, MAIN, MARGIN, MODES, SMALL, asked, boot, dice, display, inside, newFolder, position, size } from './overlay_placement_kit.mjs';
import './overlay_drag_checks.mjs'; // after the player drags it, the location does not change on its own
import './overlay_return_checks.mjs'; // moves up to fit and back again, Esc, reopening, and minimum height

test('125% e 150%: modo, tamanho, canto e o clique devolvido nunca engordam a janela', async () => {
  // Measured in Electron 45 at 125%: requesting 325 × 185 returns 327 × 187.
  const main = await boot({ displays: [display(1, 0, 0, 1536, 864, 1.25)], rounding: 2 });
  for (let i = 0; i < 60; i += 1) {
    main.overlay.ask('set-mode', MODES[i % 3]);
    main.overlay.ask('overlay-corner', CORNERS[i % 5]);
    main.overlay.emit('restore'); // restores click handling: moves 1 px and back
    main.overlay.emit('show');
    main.drag(200 + i, 100);
  }
  main.fit(331, 187);
  for (let i = 0; i < 60; i += 1) main.overlay.emit('restore');
  assert.deepEqual(size(asked(main.overlay)), [331, 187]);
});

test('canto: em todo modo e tamanho o overlay fica preso a ele, com a margem, e volta depois de crescer', async () => {
  const main = await boot({ displays: [MAIN] });
  const area = MAIN.workArea;
  for (const corner of CORNERS) {
    main.overlay.ask('overlay-corner', corner);
    for (const [width, height] of [[325, 185], [286, 90], [520, 296], [325, 460], [280, 40], [600, 900], [325, 185]]) {
      main.fit(width, height);
      const b = asked(main.overlay);
      assert.deepEqual(size(b), [width, height]);
      const right = area.width - b.x - width;
      const bottom = area.height - b.y - height;
      if (corner === 'center') assert.ok(Math.abs(b.x - right) <= 1 && Math.abs(b.y - bottom) <= 1, corner);
      else {
        assert.equal(corner.endsWith('left') ? b.x : right, MARGIN, `${corner} ${width}`);
        assert.equal(corner.startsWith('top') ? b.y : bottom, MARGIN, `${corner} ${height}`);
      }
    }
    for (const mode of MODES) {
      main.overlay.ask('set-mode', mode);
      const b = asked(main.overlay);
      assert.deepEqual(size(b), { extended: [325, 185], compact: [286, 90], minimal: [280, 40] }[mode], 'o tamanho do modo, até a página medir');
      if (corner.startsWith('bottom')) assert.equal(area.height - b.y - b.height, MARGIN, `${corner} ${mode}`);
    }
  }
});

test('arrastado para perto da borda: cresce para dentro da tela e, ao encolher, volta ao lugar escolhido', async () => {
  const main = await boot({ displays: [MAIN] });
  main.fit(325, 185);
  main.drag(1590, 850);
  assert.deepEqual(position(asked(main.overlay)), [1590, 850]);
  main.fit(325, 460); // settings open in the footer
  assert.ok(inside(asked(main.overlay), MAIN));
  main.fit(600, 900);
  assert.ok(inside(asked(main.overlay), MAIN));
  main.fit(325, 185);
  assert.deepEqual(position(asked(main.overlay)), [1590, 850], 'antes, o overlay ia subindo a cada fala do Breu');
});

test('arrastado para fora volta inteiro, e o lugar salvo é o de dentro', async () => {
  const main = await boot({ displays: [MAIN] });
  main.fit(325, 185);
  main.drag(1900, 1060);
  assert.ok(inside(asked(main.overlay), MAIN));
  const saved = JSON.parse(readFileSync(join(main.folder, 'window.json'), 'utf8'));
  assert.deepEqual([saved.x, saved.y, saved.dx, saved.dy, saved.corner], [1920 - 325, 1040 - 185, 1920 - 325, 1040 - 185, null]);
  const again = await boot({ displays: [MAIN], folder: main.folder });
  assert.deepEqual(position(again.overlay.bounds), position(asked(main.overlay)));
});

test('no meio do arrasto, conteúdo que muda não tira a janela da mão; sem o fim do arrasto, ela obedece de novo', async () => {
  mock.timers.enable({ apis: ['Date'], now: 1_000_000 });
  try {
    const main = await boot({ displays: [MAIN] });
    main.overlay.ask('overlay-corner', 'bottom-right');
    main.overlay.emit('will-move', {});
    Object.assign(main.overlay.bounds, { x: 700, y: 300 });
    main.fit(325, 300);
    assert.deepEqual(asked(main.overlay), { x: 700, y: 300, width: 325, height: 300 });
    mock.timers.tick(61_000); // 'moved' did not arrive
    main.fit(325, 301);
    assert.equal(1920 - asked(main.overlay).x - 325, MARGIN);
    main.overlay.emit('will-move', {});
    Object.assign(main.overlay.bounds, { x: 800, y: 300 });
    main.overlay.ask('overlay-corner', 'top-left'); // the corner takes effect immediately
    assert.deepEqual(position(asked(main.overlay)), [MARGIN, MARGIN]);
    main.overlay.emit('will-move', {});
    Object.assign(main.overlay.bounds, { x: -4000, y: 300 });
    main.openDashboard().load().ask('show-overlay'); // does not wait for the drag to end
    assert.ok(inside(asked(main.overlay), MAIN));
  } finally {
    mock.timers.reset();
  }
});

test('arrastar solta o canto: o próximo tamanho não puxa o overlay de volta para ele', async () => {
  const main = await boot({ displays: [MAIN] });
  main.overlay.ask('overlay-corner', 'top-right');
  main.drag(300, 400);
  main.fit(325, 200);
  assert.deepEqual(position(asked(main.overlay)), [300, 400]);
  const again = await boot({ displays: [MAIN], folder: main.folder });
  assert.deepEqual(position(again.overlay.bounds), [300, 400]);
});

test('canto e modo valem na próxima abertura', async () => {
  const main = await boot({ displays: [MAIN] });
  main.overlay.ask('set-mode', 'minimal');
  main.overlay.ask('overlay-corner', 'bottom-right');
  const again = await boot({ displays: [MAIN], folder: main.folder });
  assert.equal(again.overlay.ask('get-mode'), 'minimal');
  assert.deepEqual(again.overlay.bounds, { x: 1920 - 24 - 280, y: 1040 - 24 - 40, width: 280, height: 40 });
  again.fit(400, 120);
  assert.deepEqual(asked(again.overlay), { x: 1920 - 24 - 400, y: 1040 - 24 - 120, width: 400, height: 120 }, 'continua preso a ele');
});

test('dois monitores: o canto é o do monitor onde o overlay está, mesmo com coordenada negativa', async () => {
  const main = await boot({ displays: [MAIN, LEFT] });
  main.fit(325, 185);
  main.drag(-800, 100);
  for (const corner of CORNERS) {
    main.overlay.ask('overlay-corner', corner);
    assert.ok(inside(asked(main.overlay), LEFT), corner);
  }
  main.fit(600, 900); // larger than the monitor (824 usable height): stays within it without crossing into its neighbor
  assert.ok(inside(asked(main.overlay), LEFT));
  main.drag(900, 500);
  main.overlay.ask('overlay-corner', 'top-left');
  assert.ok(inside(asked(main.overlay), MAIN));
});

test('monitor desligado: o overlay vai para a tela que sobrou e fica nela; na próxima abertura, vale o lugar escolhido', async () => {
  for (const place of [(main) => main.drag(-800, 100), (main) => main.overlay.ask('overlay-corner', 'bottom-left')]) {
    const main = await boot({ displays: [MAIN, LEFT] });
    main.fit(325, 185);
    main.drag(-900, 50);
    place(main);
    const chosen = asked(main.overlay);
    main.screens.list = [MAIN];
    main.electron.screen.emit('display-removed', {}, LEFT);
    assert.ok(inside(asked(main.overlay), MAIN));
    main.fit(325, 186);
    main.fit(325, 185);
    assert.ok(inside(asked(main.overlay), MAIN));
    const moved = position(main.overlay.bounds);
    main.screens.list = [MAIN, LEFT];
    main.electron.screen.emit('display-added', {}, LEFT);
    main.electron.screen.emit('display-metrics-changed', {}, LEFT);
    main.fit(325, 190);
    main.fit(325, 185);
    main.overlay.emit('restore');
    assert.deepEqual(position(main.overlay.bounds), moved, 'não pula sozinho de um monitor para o outro');
    const again = await boot({ displays: [MAIN, LEFT], folder: main.folder });
    assert.deepEqual(position(again.overlay.bounds), position(chosen));
  }
});

test('monitor reordenado: o overlay segue o monitor dele, não a coordenada antiga', async () => {
  const main = await boot({ displays: [MAIN, LEFT] });
  main.drag(-1436, -100); // 100 × 100 inside the second monitor
  const moved = display(2, 1920, 0, 1536, 864, 1.25);
  const again = await boot({ displays: [MAIN, moved], folder: main.folder });
  assert.deepEqual(position(again.overlay.bounds), [2020, 100]);
});

test('o Windows mexeu na janela sem mudar a tela: a que está num canto volta para ele', async () => {
  const main = await boot({ displays: [MAIN] });
  main.overlay.ask('overlay-corner', 'bottom-right');
  const right = position(asked(main.overlay));
  Object.assign(main.overlay.bounds, { x: 5, y: 5 });
  main.electron.screen.emit('display-metrics-changed');
  assert.deepEqual(position(main.overlay.bounds), right);
});

test('resolução e escala trocadas com o app aberto: o overlay continua inteiro na tela, no mesmo canto', async () => {
  const main = await boot({ displays: [MAIN] });
  main.overlay.ask('overlay-corner', 'bottom-right');
  for (const next of [display(1, 0, 0, 1280, 720, 1.5), display(1, 0, 0, 1536, 864, 1.25), SMALL, MAIN]) {
    main.screens.list = [{ ...next, id: 1 }];
    main.electron.screen.emit('display-metrics-changed', {}, next, ['scaleFactor']);
    const b = asked(main.overlay);
    assert.ok(inside(b, next));
    assert.equal(next.workArea.width - b.x - b.width, MARGIN);
    assert.equal(next.workArea.height - b.y - b.height, MARGIN);
  }
});

test('janela maior que a tela (720p em 150%): cortada na área útil, e volta ao tamanho dela quando couber', async () => {
  const narrow = await boot({ displays: [display(1, 0, 0, 480, 800)] }); // portrait orientation
  narrow.fit(600, 300);
  assert.deepEqual(asked(narrow.overlay), { x: 0, y: 160, width: 480, height: 300 });
  const main = await boot({ displays: [SMALL] });
  for (const corner of [null, ...CORNERS]) {
    if (corner) main.overlay.ask('overlay-corner', corner);
    main.fit(600, 900);
    assert.ok(inside(asked(main.overlay), SMALL), String(corner));
    assert.deepEqual(size(asked(main.overlay)), [600, 440]);
    main.fit(325, 185);
    assert.deepEqual(size(asked(main.overlay)), [325, 185]);
  }
});

test('tamanho pedido pela página: só do overlay, só número, entre o mínimo e o máximo', async () => {
  const main = await boot({ displays: [MAIN] });
  main.fit(325, 185);
  const count = main.overlay.placed.length;
  for (const bad of [[NaN, 100], [100, NaN], [Infinity, 100], ['300', '200'], [null, null], [undefined, 1], [{}, []]]) main.fit(...bad);
  main.openDashboard().load().ask('fit-size', 300, 300);
  assert.equal(main.overlay.placed.length, count);
  main.fit(1, 1);
  assert.deepEqual(size(asked(main.overlay)), [160, 24]);
  main.fit(99999, 99999);
  assert.deepEqual(size(asked(main.overlay)), [600, 900]);
  main.fit(300.2, 100.7);
  assert.deepEqual(size(asked(main.overlay)), [301, 101]);
  const same = main.overlay.placed.length;
  main.fit(301, 101);
  assert.equal(main.overlay.placed.length, same, 'o mesmo tamanho não mexe na janela');
});

test('canto e modo desconhecidos são ignorados', async () => {
  const main = await boot({ displays: [MAIN] });
  const before = JSON.stringify(asked(main.overlay));
  for (const bad of ['middle', '', null, 1, {}, 'constructor', '__proto__']) {
    main.overlay.ask('overlay-corner', bad);
    main.overlay.ask('set-mode', bad);
  }
  assert.equal(JSON.stringify(asked(main.overlay)), before);
  assert.equal(main.overlay.ask('get-mode'), 'extended');
});

test('minimizado pelo Windows: nada é gravado como posição restaurada, e ao voltar ele vai para o lugar', async () => {
  const main = await boot({ displays: [MAIN] });
  main.overlay.ask('overlay-corner', 'bottom-right');
  main.overlay.minimized = true;
  Object.assign(main.overlay.bounds, { x: -32000, y: -32000 });
  const count = main.overlay.placed.length;
  main.fit(325, 300);
  main.electron.screen.emit('display-metrics-changed');
  assert.equal(main.overlay.placed.length, count);
  main.overlay.minimized = false;
  main.overlay.emit('restore');
  const b = asked(main.overlay);
  assert.deepEqual([1920 - b.x - b.width, 1040 - b.y - b.height, b.height], [MARGIN, MARGIN, 300]);
});

test('window.json estranho: o overlay abre inteiro numa tela, sempre', async () => {
  const strange = [
    {},
    { x: 1e9, y: -1e9 },
    { x: 'abc', y: null },
    { x: 100, y: 100, display: 999, dx: 5000, dy: 5000 },
    { display: 1, dx: 1e12, dy: -1e12 },
    { display: 1, dx: 'x', dy: 2 },
    { corner: 'lugar nenhum', mode: 'gigante', x: 5000, y: 5000 },
    { corner: 'bottom-right', display: 42 },
    { corner: 'bottom-left', display: 2, x: -800, y: 100 }, // disconnected monitor
  ];
  for (const saved of strange) {
    const folder = newFolder();
    writeFileSync(join(folder, 'window.json'), JSON.stringify(saved));
    const { overlay } = await boot({ displays: [MAIN], folder });
    assert.ok(inside(overlay.bounds, MAIN), JSON.stringify(saved));
  }
});

test('window.json de antes (sem canto): reabre no mesmo lugar do mesmo monitor', async () => {
  const folder = newFolder();
  writeFileSync(join(folder, 'window.json'), JSON.stringify({ mode: 'compact', x: -700, y: 0, display: 2, dx: 836, dy: 200 }));
  const { overlay } = await boot({ displays: [MAIN, LEFT], folder });
  assert.deepEqual(overlay.bounds, { x: -700, y: 0, width: 286, height: 90 });
});

test('segunda abertura do app e "Mostrar o overlay" trazem o overlay para a tela, de onde ele estiver', async () => {
  const main = await boot({ displays: [MAIN] });
  const dashboard = main.openDashboard().load();
  for (const show of [() => main.app.emit('second-instance'), () => dashboard.ask('show-overlay'), () => dashboard.ask('overlay-visible', true)]) {
    Object.assign(main.overlay.bounds, { x: -9000, y: 9000 });
    main.overlay.minimized = true;
    show();
    assert.equal(main.overlay.minimized, false);
    assert.ok(inside(main.overlay.bounds, MAIN));
    assert.ok(main.overlay.visible);
  }
});

test('verificação ao abrir: encostado na borda em 125% não é "fora da tela"; fora de verdade é', async () => {
  const main = await boot({ displays: [display(1, 0, 0, 1536, 864, 1.25)], rounding: 2 });
  const dashboard = main.openDashboard().load();
  main.fit(325, 185);
  main.drag(1536 - 325, 824 - 185);
  assert.equal(dashboard.ask('display-check').overlay_on_screen, true);
  assert.equal(dashboard.ask('display-check').scale, 1.25);
  Object.assign(main.overlay.bounds, { x: 1536 - 300 });
  assert.equal(dashboard.ask('display-check').overlay_on_screen, false);
});

test('dashboard: em tela pequena abre do tamanho da área útil, com o mínimo que cabe', async () => {
  const small = (await boot({ displays: [SMALL] })).openDashboard().options;
  assert.deepEqual([small.width, small.height, small.minWidth, small.minHeight], [853, 440, 853, 440]);
  const normal = (await boot({ displays: [MAIN] })).openDashboard().options;
  assert.deepEqual([normal.width, normal.height, normal.minWidth, normal.minHeight], [1280, 780, 960, 600]);
});

test('qualquer sequência de ações termina com o overlay inteiro numa tela (2.000 passos sorteados)', async () => {
  const random = dice(20261130);
  const setups = [[MAIN], [MAIN, LEFT], [SMALL], [LEFT, MAIN], [display(1, 0, 0, 1280, 720, 1.5), display(5, 1280, -300, 1080, 1920, 1)]];
  const main = await boot({ displays: setups[1], rounding: 2 });
  for (let i = 0; i < 2000; i += 1) {
    const steps = [
      () => main.fit(random(800), random(1100)),
      () => main.overlay.ask('set-mode', MODES[random(3)]),
      () => main.overlay.ask('overlay-corner', CORNERS[random(5)]),
      () => main.drag(random(6000) - 3000, random(4000) - 2000),
      () => main.overlay.emit('restore'),
      () => {
        main.screens.list = setups[random(setups.length)];
        main.electron.screen.emit('display-metrics-changed');
      },
    ];
    const step = random(steps.length);
    steps[step]();
    const b = asked(main.overlay);
    assert.ok(
      main.screens.list.some((d) => inside(b, d)),
      `passo ${i} (${step}): ${JSON.stringify(b)}`,
    );
  }
});
