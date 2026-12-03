// Telas, janela e ações de mentira dos testes do lugar do overlay (overlay_placement_checks e overlay_drag_checks). Não é teste.
import { bootMain, newFolder } from './electron_main_kit.mjs';

const CORNERS = ['top-left', 'top-right', 'bottom-left', 'bottom-right', 'center'];
const MODES = ['extended', 'compact', 'minimal'];
const MARGIN = 24;

const display = (id, x, y, width, height, scaleFactor = 1) => ({
  id,
  scaleFactor,
  bounds: { x, y, width, height },
  workArea: { x, y, width, height: height - 40 }, // barra de tarefas embaixo
});
const MAIN = display(1, 0, 0, 1920, 1080);
const LEFT = display(2, -1536, -200, 1536, 864, 1.25); // segundo monitor, à esquerda, em 125%
const SMALL = display(3, 0, 0, 853, 480, 1.5); // 720p em 150%

const inside = (b, { workArea: a }) => b.x >= a.x && b.y >= a.y && b.x + b.width <= a.x + a.width && b.y + b.height <= a.y + a.height;
// Onde a janela está (o arredondamento do Windows só aparece no getBounds).
const asked = (overlay) => ({ ...overlay.bounds });
const size = ({ width, height }) => [width, height];
const position = ({ x, y }) => [x, y];

// Sorteio que se repete: o mesmo número de partida dá a mesma sequência (mulberry32; um congruencial de módulo 2^31 repete os mesmos
// poucos passos quando se usa só o resto da divisão).
function dice(seed) {
  let state = seed | 0;
  return (n) => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) % n;
  };
}

async function boot(options) {
  const main = await bootMain(options);
  main.overlay.load();
  main.fit = (width, height) => main.overlay.ask('fit-size', width, height);
  main.drag = (x, y) => {
    main.overlay.emit('will-move', {});
    Object.assign(main.overlay.bounds, { x, y });
    main.overlay.emit('moved');
  };
  return main;
}

export { CORNERS, LEFT, MAIN, MARGIN, MODES, SMALL, asked, boot, dice, display, inside, newFolder, position, size };
