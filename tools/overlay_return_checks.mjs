// Overlay moves up to fit and comes back, a drop outside the edge, Esc, reopening, and minimum height (overlay-placement.cjs), at
// 100%, 125%, and 150%. Imported by overlay_placement_checks.mjs (does not run on its own).
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { MAIN, MARGIN, MODES, asked, boot, display, inside, newFolder, position } from './overlay_placement_kit.mjs';

// ---------- Moves up to fit and comes back (found on the minimal bar, which gains lines below) ----------

const SCALES = { '100%': [display(1, 0, 0, 1920, 1080), 0, 0], '125%': [display(1, 0, 0, 1536, 864, 1.25), 2, 1], '150%': [display(1, 0, 0, 1280, 720, 1.5), 2, -1] };

for (const [name, [screen, rounding, shift]] of Object.entries(SCALES)) {
  test(`barra mínima encostada embaixo em ${name}: cresce, sobe, encolhe e volta, 200 vezes, sem sobrar um pixel`, async () => {
    const main = await boot({ displays: [screen], rounding });
    main.overlay.ask('set-mode', 'minimal');
    main.fit(280, 40);
    const floor = screen.workArea.height;
    main.drag(400, floor - 40);
    for (let i = 0; i < 200; i += 1) {
      const height = [57, 60, 97, 300, 900][i % 5];
      main.fit(280, height);
      assert.equal(main.overlay.bounds.y + main.overlay.bounds.height, floor, `cresce ${i}: encosta embaixo e cabe`);
      if (i % 3 === 0) main.overlay.emit('restore'); // click handling restored during the upward move
      if (i % 4 === 0) main.electron.screen.emit('display-metrics-changed');
      if (i % 7 === 0) main.fit(280, 45); // shrinks in two steps
      main.fit(280, 40);
      assert.deepEqual(main.overlay.bounds, { x: 400, y: floor - 40, width: 280, height: 40 }, `volta ${i}`);
    }
  });

  test(`em ${name}, com a posição lida arredondada, as idas e voltas não acumulam desvio`, async () => {
    const main = await boot({ displays: [screen], rounding, shift });
    main.drag(400, screen.workArea.height - 260);
    main.fit(325, 460);
    main.fit(325, 185);
    const start = { ...main.overlay.bounds };
    assert.ok(Math.abs(start.x - 400) <= 1 && Math.abs(start.y - (screen.workArea.height - 260)) <= 1, 'no máximo o arredondamento, uma vez');
    for (let i = 0; i < 200; i += 1) {
      main.fit(325, 460);
      main.overlay.emit('restore');
      main.fit(325, 185);
    }
    assert.deepEqual(main.overlay.bounds, start);
  });

  test(`em ${name}, quem está num canto de baixo cresce para cima e volta, 200 vezes`, async () => {
    const main = await boot({ displays: [screen], rounding, shift });
    main.overlay.ask('set-mode', 'minimal');
    for (const corner of ['bottom-left', 'bottom-right']) {
      main.overlay.ask('overlay-corner', corner);
      const start = { ...main.overlay.bounds };
      for (let i = 0; i < 100; i += 1) {
        main.fit(280, [57, 97, 300][i % 3]);
        main.fit(280, 40);
        assert.deepEqual(main.overlay.bounds, start, `${corner} ${i}`);
      }
    }
  });
}

test('subida no meio: arrastar ou escolher um canto descarta o lugar de antes', async () => {
  const main = await boot({ displays: [MAIN] });
  main.fit(280, 40);
  main.drag(400, 1000);
  main.fit(280, 300);
  assert.equal(main.overlay.bounds.y, 740, 'subiu para caber');
  main.drag(420, 600);
  main.fit(280, 40);
  assert.deepEqual(position(main.overlay.bounds), [420, 600], 'vale o arrasto, não o lugar de antes da subida');

  main.drag(400, 1000);
  main.fit(280, 300);
  main.overlay.ask('overlay-corner', 'top-left');
  main.fit(280, 40);
  assert.deepEqual(position(main.overlay.bounds), [MARGIN, MARGIN]);

  main.drag(400, 1000);
  main.fit(280, 300);
  main.drag(400, 741); // a 1 px drag during the upward move already counts as a choice (and does not fit: move back 1 px)
  main.fit(280, 40);
  assert.deepEqual(position(main.overlay.bounds), [400, 740]);
});

test('subida no meio e o app fecha: na próxima abertura, o lugar é o escolhido, não o da subida', async () => {
  const main = await boot({ displays: [MAIN] });
  main.overlay.ask('set-mode', 'minimal');
  main.drag(400, 1000);
  main.fit(280, 300);
  const again = await boot({ displays: [MAIN], folder: main.folder });
  again.fit(280, 40);
  assert.deepEqual(position(again.overlay.bounds), [400, 1000]);
});

test('sem nunca ter arrastado: a posição inicial também vai e volta', async () => {
  const main = await boot({ displays: [display(1, 0, 0, 853, 480, 1.5)], rounding: 2 });
  const start = position(main.overlay.bounds);
  for (let i = 0; i < 50; i += 1) {
    main.fit(325, 420);
    main.fit(325, 185);
  }
  assert.deepEqual(position(main.overlay.bounds), start);
});

// ---------- Dropped outside the edge, Esc at fractional scale, and reopening ----------

for (const [name, [screen, rounding, shift]] of Object.entries({ ...SCALES, '100% lido 1 px errado': [display(1, 0, 0, 1920, 1080), 0, 1] })) {
  test(`solto fora da borda em ${name}: o lugar é onde coube, e encolher não o tira de lá`, async () => {
    const { width, height } = screen.workArea;
    for (const [x, y] of [
      [width - 20, height - 10],
      [width - 20, 300],
      [400, height - 10],
      [-60, -60],
      [5000, 5000],
    ]) {
      const main = await boot({ displays: [screen], rounding, shift });
      main.fit(325, 185);
      main.drag(x, y);
      const placed = position(main.overlay.bounds);
      const saved = JSON.parse(readFileSync(join(main.folder, 'window.json'), 'utf8'));
      assert.deepEqual(placed, [saved.x, saved.y]);
      for (const next of [
        [286, 90],
        [280, 38],
        [325, 185],
        [160, 24],
      ]) {
        main.fit(...next);
        assert.deepEqual(position(main.overlay.bounds), placed, `${x},${y} com ${next}`);
      }
      main.overlay.emit('restore');
      main.electron.screen.emit('display-metrics-changed');
      assert.deepEqual(position(main.overlay.bounds), placed);
    }
  });

  test(`Esc no arrasto em ${name}: o canto continua valendo e salvo, com o conteúdo mudando ou não`, async () => {
    for (const grows of [false, true]) {
      const main = await boot({ displays: [screen], rounding, shift });
      main.overlay.ask('overlay-corner', 'bottom-right');
      main.fit(325, 185);
      const before = { ...main.overlay.bounds };
      main.overlay.emit('will-move', {});
      Object.assign(main.overlay.bounds, { x: 500, y: 300 });
      main.overlay.emit('will-move', {});
      if (grows) main.fit(325, 240);
      Object.assign(main.overlay.bounds, { x: before.x, y: before.y }); // Windows restores the window to its location
      main.overlay.emit('moved');
      main.fit(325, 300);
      assert.deepEqual(
        [screen.workArea.width - main.overlay.bounds.x - 325, screen.workArea.height - main.overlay.bounds.y - 300],
        [MARGIN, MARGIN],
        `cresce: ${grows}`,
      );
      assert.equal(JSON.parse(readFileSync(join(main.folder, 'window.json'), 'utf8')).corner, 'bottom-right');
    }
  });
}

test('solto entre dois monitores: fica no que tem mais dele, e trocar de modo ou tamanho não o faz pular para o outro', async () => {
  const right = display(2, 1920, 0, 1920, 1080);
  for (const [x, expected] of [
    [1740, 1920 - 325],
    [1760, 1920],
  ]) {
    const main = await boot({ displays: [MAIN, right] });
    main.fit(325, 185);
    main.drag(x, 400);
    assert.deepEqual(position(main.overlay.bounds), [expected, 400]);
    for (const mode of [...MODES, ...MODES]) {
      main.overlay.ask('set-mode', mode);
      main.fit(...{ extended: [325, 185], compact: [286, 90], minimal: [280, 38] }[mode]);
      assert.deepEqual(position(main.overlay.bounds), [expected, 400], mode);
    }
    main.fit(600, 185);
    main.fit(325, 185);
    assert.deepEqual(position(main.overlay.bounds), [expected, 400]);
    const again = await boot({ displays: [MAIN, right], folder: main.folder });
    assert.deepEqual(position(again.overlay.bounds), [expected, 400]);
  }
});

test('reabrir: o overlay menor que o tamanho inicial do modo, encostado embaixo ou à direita, volta ao lugar dele', async () => {
  for (const [w, h, x, y] of [
    [325, 140, 400, 900],
    [260, 150, 1660, 890],
    [280, 24, 1640, 1016],
    [160, 40, 1760, 1000],
  ]) {
    const main = await boot({ displays: [MAIN] });
    main.fit(w, h);
    main.drag(x, y);
    assert.deepEqual(position(main.overlay.bounds), [x, y]);
    const again = await boot({ displays: [MAIN], folder: main.folder });
    assert.ok(inside(asked(again.overlay), MAIN), 'nasce inteiro na tela');
    again.fit(w, h);
    assert.deepEqual(position(again.overlay.bounds), [x, y]);
  }
});

// ---------- Minimum window height ----------

test('a janela é do tamanho do conteúdo em todo modo e fonte (70% a 160%): nunca menor, e sem sobra que segure clique do jogo', async () => {
  const main = await boot({ displays: [MAIN] });
  const base = { extended: [325, 185], compact: [286, 90], minimal: [280, 38] };
  for (const mode of MODES) {
    main.overlay.ask('set-mode', mode);
    for (let font = 70; font <= 160; font += 5) {
      const [width, height] = base[mode].map((value) => (value * font) / 100);
      main.fit(width, height);
      assert.deepEqual([asked(main.overlay).width, asked(main.overlay).height], [Math.ceil(Math.min(600, width)), Math.ceil(height)], `${mode} ${font}%`);
    }
  }
  assert.ok(main.overlay.options.minHeight <= Math.floor(38 * 0.7), 'o Windows também não segura a janela mais alta que a barra');
});

test('arquivo salvo pela versão de 40 px de altura mínima abre no mesmo lugar', async () => {
  for (const [x, y] of [
    [400, 1000], // bar flush with the bottom: 1040 − 40
    [1640, 1000],
    [24, 160],
    [0, 0],
  ]) {
    const folder = newFolder();
    writeFileSync(join(folder, 'window.json'), JSON.stringify({ mode: 'minimal', x, y, display: 1, dx: x, dy: y }));
    const main = await boot({ displays: [MAIN], folder });
    assert.deepEqual(position(main.overlay.bounds), [x, y]);
    for (const height of [38, 27, 57, 38]) {
      main.fit(280, height);
      if (height <= 40) assert.deepEqual(position(main.overlay.bounds), [x, y]);
    }
  }
});

// ---------- Tolerance and corner on another monitor ----------

test('o Windows moveu 5 px quem arrastou: já é movimento (a tolerância é só o arredondamento)', async () => {
  const main = await boot({ displays: [MAIN] });
  main.fit(325, 185);
  main.drag(700, 300);
  Object.assign(main.overlay.bounds, { x: 705, y: 305 });
  main.fit(325, 190);
  assert.deepEqual(position(main.overlay.bounds), [705, 305]);
});

test('verificação ao abrir: fora por cima, por baixo ou pelos lados é fora; até 2 px é arredondamento', async () => {
  const main = await boot({ displays: [MAIN] });
  const dashboard = main.openDashboard().load();
  main.fit(325, 185);
  const at = (x, y) => {
    Object.assign(main.overlay.bounds, { x, y });
    return dashboard.ask('display-check').overlay_on_screen;
  };
  for (const [x, y] of [
    [0, 0],
    [1595, 855],
    [-2, -2],
    [1597, 857],
  ]) {
    assert.equal(at(x, y), true, `${x},${y}`);
  }
  for (const [x, y] of [
    [-5, 100],
    [100, -5],
    [1600, 100],
    [100, 860],
  ]) {
    assert.equal(at(x, y), false, `${x},${y}`);
  }
});

test('canto no monitor em que o overlay está agora: é esse que fica salvo', async () => {
  const right = display(2, 1920, 0, 1920, 1080);
  const main = await boot({ displays: [MAIN, right] });
  main.fit(325, 185);
  main.drag(700, 300);
  Object.assign(main.overlay.bounds, { x: 2500, y: 300 }); // Windows moved it to the other monitor
  main.overlay.ask('overlay-corner', 'top-left');
  assert.deepEqual(position(main.overlay.bounds), [1920 + MARGIN, MARGIN]);
  const { display: saved, dx, dy } = JSON.parse(readFileSync(join(main.folder, 'window.json'), 'utf8'));
  assert.deepEqual({ saved, dx, dy }, { saved: 2, dx: MARGIN, dy: MARGIN });
  const again = await boot({ displays: [MAIN, right], folder: main.folder });
  assert.deepEqual(position(again.overlay.bounds), [1920 + MARGIN, MARGIN]);
});

test('canto escolhido com o overlay minimizado: vale o monitor em que ele estava, não o canto da tela para onde o Windows o leva', async () => {
  const right = display(2, 1920, 0, 1920, 1080);
  const main = await boot({ displays: [MAIN, right] });
  main.fit(325, 185);
  main.drag(2500, 300);
  main.overlay.minimized = true;
  const shown = { ...main.overlay.bounds };
  Object.assign(main.overlay.bounds, { x: -32000, y: -32000 });
  main.overlay.ask('overlay-corner', 'top-right');
  main.overlay.minimized = false;
  Object.assign(main.overlay.bounds, shown);
  main.overlay.emit('restore');
  assert.deepEqual(position(main.overlay.bounds), [1920 + 1920 - 325 - MARGIN, MARGIN]);
});

// ---------- Minimized while the content changes ----------

for (const [name, place] of [
  ['no meio da tela', (main) => main.drag(700, 300)],
  ['embaixo', (main) => main.drag(400, 855)],
  ['no canto', (main) => main.overlay.ask('overlay-corner', 'top-left')],
]) {
  test(`minimizado com o conteúdo crescendo, ${name}: ao voltar e encolher, a janela tem o tamanho da página, no mesmo lugar`, async () => {
    const main = await boot({ displays: [MAIN] });
    main.fit(325, 185);
    place(main);
    const before = { ...main.overlay.bounds };
    main.overlay.minimized = true;
    main.overlay.emit('minimize');
    main.fit(325, 460);
    main.overlay.minimized = false;
    main.overlay.emit('restore');
    await new Promise((resolve) => setImmediate(resolve));
    assert.deepEqual([main.overlay.bounds.width, main.overlay.bounds.height], [325, 460]);
    main.fit(325, 185);
    assert.deepEqual(main.overlay.bounds, before);
  });
}

// ---------- Resized by the edge ----------

for (const rounding of [0, 1, 2]) {
  test(`esticado pela borda (o Windows devolve ${rounding} px a mais): volta ao tamanho da página, no lugar de antes`, async () => {
    const main = await boot({ displays: [MAIN], rounding });
    main.fit(325, 185);
    main.drag(700, 300);
    const saved = readFileSync(join(main.folder, 'window.json'), 'utf8');
    Object.assign(main.overlay.bounds, { x: 640, y: 250, width: 590, height: 500 });
    main.overlay.emit('resized');
    assert.deepEqual(main.overlay.bounds, { x: 700, y: 300, width: 325, height: 185 });
    assert.equal(readFileSync(join(main.folder, 'window.json'), 'utf8'), saved);
    main.fit(325, 190);
    assert.deepEqual(main.overlay.bounds, { x: 700, y: 300, width: 325, height: 190 });
    main.overlay.ask('overlay-corner', 'bottom-right');
    const corner = { ...main.overlay.bounds };
    Object.assign(main.overlay.bounds, { width: 400, height: 300 });
    main.overlay.emit('resized');
    assert.deepEqual(main.overlay.bounds, corner);
  });
}

test('o Windows não faz janela com menos de 39 px: a barra de 32 px encostada na borda fica no lugar, e conta como dentro da tela', async () => {
  const main = await boot({ displays: [MAIN], floor: 39 });
  const dashboard = main.openDashboard().load();
  main.fit(188, 32);
  main.drag(700, 1008);
  for (let i = 0; i < 5; i += 1) main.fit(188 + (i % 2), 32);
  assert.deepEqual(position(main.overlay.bounds), [700, 1008]);
  assert.equal(dashboard.ask('display-check').overlay_on_screen, true);
  main.fit(188, 64);
  assert.deepEqual(position(main.overlay.bounds), [700, 976]);
  main.fit(188, 32);
  assert.deepEqual(position(main.overlay.bounds), [700, 1008]);
});
