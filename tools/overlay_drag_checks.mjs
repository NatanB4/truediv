// After the player drags the overlay, its location never changes on its own unless it cannot fit on the screen (overlay-placement.cjs).
// Imported by overlay_placement_checks.mjs (does not run on its own).
import assert from 'node:assert/strict';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { CORNERS, LEFT, MAIN, MARGIN, MODES, asked, boot, dice, display, inside, newFolder, position } from './overlay_placement_kit.mjs';

const HERE = [700, 300];
const CHANGES = {
  'barra de tarefas em cima': { ...MAIN, workArea: { x: 0, y: 40, width: 1920, height: 1040 } },
  'barra de tarefas à esquerda': { ...MAIN, workArea: { x: 80, y: 0, width: 1840, height: 1080 } },
  'barra de tarefas escondida': { ...MAIN, workArea: { x: 0, y: 0, width: 1920, height: 1080 } },
  'resolução maior': display(1, 0, 0, 2560, 1440),
  'resolução menor, em que ele ainda cabe': display(1, 0, 0, 1600, 900),
};

for (const [name, next] of Object.entries(CHANGES)) {
  test(`arrastado para fora do canto: ${name} não tira o overlay do lugar`, async () => {
    const main = await boot({ displays: [MAIN] });
    main.overlay.ask('overlay-corner', 'top-right');
    main.fit(325, 185);
    main.drag(...HERE);
    const count = main.overlay.placed.length;
    main.screens.list = [next];
    main.electron.screen.emit('display-metrics-changed', {}, next, ['workArea']);
    assert.equal(main.overlay.placed.length, count, 'nem mexe na janela');
    main.fit(325, 300);
    main.fit(325, 185);
    main.overlay.emit('restore');
    main.app.emit('second-instance');
    assert.deepEqual(position(main.overlay.bounds), HERE);
  });
}

test('arrastado: soltar dentro da tela não mexe na janela (nem 1 px de arredondamento), e o canto antigo não volta', async () => {
  const main = await boot({ displays: [MAIN], rounding: 2 });
  main.overlay.ask('overlay-corner', 'bottom-right');
  main.fit(325, 185);
  const count = main.overlay.placed.length;
  main.drag(...HERE);
  assert.equal(main.overlay.placed.length, count);
  main.drag(HERE[0] + 1, HERE[1]); // a 1 px drag also counts
  assert.equal(main.overlay.placed.length, count);
  main.fit(325, 186);
  assert.deepEqual(position(asked(main.overlay)), [HERE[0] + 1, HERE[1]]);
});

test('arrastado: escala do Windows trocada com o app aberto: fica onde o Windows o deixou, e não volta ao número antigo', async () => {
  const main = await boot({ displays: [MAIN] });
  main.fit(325, 185);
  main.drag(1500, 800);
  main.screens.list = [display(1, 0, 0, 1536, 864, 1.25)];
  Object.assign(main.overlay.bounds, { x: 1200, y: 630 }); // the same physical point at another scale
  main.electron.screen.emit('display-metrics-changed', {}, main.screens.list[0], ['scaleFactor']);
  assert.deepEqual(position(main.overlay.bounds), [1200, 630]);
  for (const next of [
    [325, 190],
    [286, 90],
    [325, 185],
  ]) {
    main.fit(...next);
  }
  main.overlay.emit('restore');
  assert.deepEqual(position(main.overlay.bounds), [1200, 630]);
});

test('arrastado: 500 tamanhos, modos, voltas, esticadas e arrastos desfeitos sorteados nunca mudam o lugar de quem cabe ali', async () => {
  const main = await boot({ displays: [MAIN, LEFT], rounding: 2 });
  const random = dice(7);
  // Cancelled drag (Esc), with another event occurring midway.
  const undone = (middle) => {
    const [x, y] = position(main.overlay.bounds);
    for (const step of [40, 80]) {
      main.overlay.emit('will-move', {});
      Object.assign(main.overlay.bounds, { x: x + step, y: y + 30 });
    }
    middle();
    Object.assign(main.overlay.bounds, { x, y });
    main.overlay.emit('moved');
  };
  const resize = () => main.fit(160 + random(440), 40 + random(600));
  for (const corner of CORNERS) {
    main.overlay.ask('overlay-corner', corner);
    main.drag(...HERE);
    for (let i = 0; i < 100; i += 1) {
      const steps = [
        () => main.fit(160 + random(440), 40 + random(600)),
        () => main.overlay.ask('set-mode', MODES[random(3)]),
        () => main.overlay.emit('restore'),
        () => main.overlay.emit('show'),
        () => main.electron.screen.emit('display-metrics-changed'),
        () => main.app.emit('second-instance'),
        () => undone(() => {}),
        () => undone(resize),
        () => undone(() => main.overlay.emit('restore')),
        () => {
          main.overlay.minimized = true;
          resize();
          main.overlay.minimized = false;
          main.overlay.emit('restore');
        },
        () => {
          main.overlay.bounds.x -= random(60);
          main.overlay.bounds.width += 50;
          main.overlay.emit('resized');
        },
      ];
      steps[random(steps.length)]();
      assert.deepEqual(position(main.overlay.bounds), HERE, `${corner}, passo ${i}`);
    }
  }
});

test('arrastado e minimizado pelo Windows: volta no mesmo lugar, com o tamanho que pediram enquanto isso', async () => {
  const main = await boot({ displays: [MAIN] });
  main.fit(325, 185);
  main.drag(...HERE);
  main.overlay.minimized = true;
  main.fit(325, 260);
  main.overlay.minimized = false;
  main.overlay.emit('restore');
  assert.deepEqual(main.overlay.bounds, { x: HERE[0], y: HERE[1], width: 325, height: 260 });
});

test('o Windows moveu a janela de quem arrastou: devolver o clique não a puxa de volta, e só a traz se ficou fora da tela', async () => {
  const main = await boot({ displays: [MAIN] });
  main.fit(325, 185);
  main.drag(...HERE);
  Object.assign(main.overlay.bounds, { x: 900, y: 450 });
  main.overlay.emit('restore');
  assert.deepEqual(asked(main.overlay), { x: 900, y: 450, width: 325, height: 185 });
  main.fit(325, 250);
  assert.deepEqual(position(main.overlay.bounds), [900, 450]);
  Object.assign(main.overlay.bounds, { x: 1900, y: 450 });
  main.overlay.emit('restore');
  assert.deepEqual(asked(main.overlay), { x: 1920 - 325, y: 450, width: 325, height: 250 });
});

test('arrastado, e a resolução caiu: só se move se não couber, e o novo lugar é o que sobrou', async () => {
  const main = await boot({ displays: [MAIN] });
  main.fit(325, 185);
  main.drag(1500, 800);
  main.screens.list = [display(1, 0, 0, 1280, 720)];
  main.electron.screen.emit('display-metrics-changed');
  const moved = position(main.overlay.bounds);
  assert.ok(inside(asked(main.overlay), main.screens.list[0]));
  main.screens.list = [MAIN];
  main.electron.screen.emit('display-metrics-changed');
  main.fit(325, 190);
  main.fit(325, 185);
  assert.deepEqual(position(main.overlay.bounds), moved, 'não volta sozinho');
});

test('arrastado perto da borda e crescido: um aviso de tela no meio não troca o lugar escolhido', async () => {
  const main = await boot({ displays: [MAIN] });
  main.fit(325, 185);
  main.drag(1500, 850);
  main.fit(325, 460); // moved up to fit
  main.electron.screen.emit('display-metrics-changed');
  main.app.emit('second-instance');
  main.fit(325, 185);
  assert.deepEqual(position(main.overlay.bounds), [1500, 850]);
});

test('mudou de tamanho no monitor novo: a janela cortada na tela pequena volta ao tamanho pedido ao ser arrastada para a grande', async () => {
  const main = await boot({ displays: [display(1, 0, 0, 480, 800), display(2, 480, 0, 1920, 1080)] });
  main.fit(600, 300);
  assert.equal(asked(main.overlay).width, 480);
  main.drag(900, 200);
  assert.deepEqual(asked(main.overlay), { x: 900, y: 200, width: 600, height: 300 });
});

test('arrasto cancelado com Esc (a janela volta para onde estava): o canto continua valendo', async () => {
  const main = await boot({ displays: [MAIN] });
  main.overlay.ask('overlay-corner', 'bottom-right');
  main.fit(325, 185);
  const [x, y] = position(asked(main.overlay));
  main.drag(x, y);
  main.fit(325, 300);
  assert.equal(1040 - asked(main.overlay).y - 300, MARGIN);
});

test('soltar logo depois de o conteúdo mudar no meio do arrasto também conta: o canto não puxa a janela de volta', async () => {
  const main = await boot({ displays: [MAIN] });
  main.overlay.ask('overlay-corner', 'top-right');
  main.fit(325, 185);
  main.overlay.emit('will-move', {});
  Object.assign(main.overlay.bounds, { x: HERE[0], y: HERE[1] });
  main.fit(325, 300); // new loot with the mouse stationary
  main.overlay.emit('will-move', {});
  main.overlay.emit('moved');
  main.fit(325, 190);
  assert.deepEqual(position(main.overlay.bounds), HERE);
  const again = await boot({ displays: [MAIN], folder: main.folder });
  assert.deepEqual(position(again.overlay.bounds), HERE);
});

test('Esc depois de o conteúdo mudar no meio do arrasto: volta ao canto, com o tamanho novo', async () => {
  const main = await boot({ displays: [MAIN] });
  main.overlay.ask('overlay-corner', 'bottom-right');
  main.fit(325, 185);
  const start = position(asked(main.overlay));
  main.overlay.emit('will-move', {});
  Object.assign(main.overlay.bounds, { x: HERE[0], y: HERE[1] });
  main.fit(325, 300);
  Object.assign(main.overlay.bounds, { x: start[0], y: start[1] });
  main.overlay.emit('moved');
  assert.deepEqual([1920 - asked(main.overlay).x - 325, 1040 - asked(main.overlay).y - 300], [MARGIN, MARGIN]);
});

test('canto escolhido numa versão anterior (salvo como posição): na atualização o overlay fica onde estava', async () => {
  const folder = newFolder();
  writeFileSync(join(folder, 'window.json'), JSON.stringify({ mode: 'extended', x: 1571, y: 831, display: 1, dx: 1571, dy: 831 }));
  const main = await boot({ displays: [MAIN], folder });
  assert.deepEqual(position(main.overlay.bounds), [1571, 831]);
  main.fit(325, 100);
  assert.deepEqual(position(main.overlay.bounds), [1571, 831]);
});

// ---------- Cancelled drag (Esc) with another event midway ----------

for (const shift of [0, 1]) {
  test(`Esc depois de o clique ser devolvido no meio do arrasto (posição lida com ${shift} px a mais): fica onde estava`, async () => {
    const main = await boot({ displays: [MAIN], shift });
    main.fit(325, 185);
    main.drag(700, 300);
    const before = position(main.overlay.bounds);
    const near = (want) => position(main.overlay.bounds).forEach((value, i) => assert.ok(Math.abs(value - want[i]) <= shift, `${position(main.overlay.bounds)} e não ${want}`));
    main.overlay.emit('will-move', {});
    Object.assign(main.overlay.bounds, { x: 780, y: 330 });
    main.overlay.emit('restore'); // the screen is locked or another window is on top: click handling is restored
    near([780, 330]); // stays where the player is dragging it
    Object.assign(main.overlay.bounds, { x: before[0], y: before[1] });
    main.overlay.emit('moved');
    near(before);
    main.fit(325, 190);
    near(before);
  });
}

test('subiu para caber, e o Esc veio depois de o conteúdo mudar no meio do arrasto: ao encolher volta ao lugar escolhido', async () => {
  const main = await boot({ displays: [MAIN] });
  main.fit(280, 40);
  main.drag(400, 1000);
  main.fit(280, 300);
  assert.deepEqual(position(main.overlay.bounds), [400, 740]);
  main.overlay.emit('will-move', {});
  Object.assign(main.overlay.bounds, { x: 800, y: 300 });
  main.fit(280, 310);
  Object.assign(main.overlay.bounds, { x: 400, y: 740 });
  main.overlay.emit('moved');
  main.fit(280, 40);
  assert.deepEqual(position(main.overlay.bounds), [400, 1000]);
});

test('minimizado, restaurado e só então esticado pela borda: volta ao tamanho da página, no lugar de antes', async () => {
  const main = await boot({ displays: [MAIN] });
  main.fit(325, 185);
  main.drag(700, 300);
  main.overlay.minimized = true;
  main.fit(325, 260);
  main.overlay.minimized = false;
  main.overlay.emit('restore');
  Object.assign(main.overlay.bounds, { x: 640, y: 250, width: 590, height: 500 });
  main.overlay.emit('resized');
  assert.deepEqual(main.overlay.bounds, { x: 700, y: 300, width: 325, height: 260 });
});
