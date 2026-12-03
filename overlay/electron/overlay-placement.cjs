// Tamanho e posição do overlay. O jogador escolhe o lugar (arrastando ou pelo canto) e a página pede o tamanho; toda mudança
// sai desses dois valores, nunca do tamanho do `getBounds()`. Dois motivos:
// - em 125% e 150% o `getBounds()` devolve 1 ou 2 px a mais do que foi pedido: cada ida e volta engordava a janela;
// - o overlay que cresce perto da borda sobe para caber, e ao encolher tem de voltar ao lugar escolhido.
// Quem arrastou nunca vê o overlay sair do lugar sozinho: só se ele não couber na tela.
const { screen } = require('electron');
const { CORNERS, ROUNDING, fitted, onScreen, relativePosition, startBounds } = require('./screen-fit.cjs');

// Tamanho inicial de cada modo com a fonte em 100%; a página ajusta em seguida (fit).
const SIZES = { extended: { width: 325, height: 185 }, compact: { width: 286, height: 90 }, minimal: { width: 280, height: 40 } };
const MODES = Object.keys(SIZES);
// Menor que a barra mínima com a fonte em 70%. O Windows ainda não deixa janela nenhuma com menos de 39 pixels reais de altura.
const MIN = { width: 160, height: 24 };
const MAX = { width: 600, height: 900 };
// O arrasto acaba no 'moved'. Se ele não vier, o arrasto deixa de valer sozinho.
const DRAG_MS = 60_000;

const clamp = (value, min, max) => Math.max(min, Math.min(max, Math.ceil(value)));
const close = (a, b, keys) => Boolean(a && b) && keys.every((key) => Math.abs(a[key] - b[key]) <= ROUNDING);
const sized = (a, b) => a.width === b.width && a.height === b.height;

function createOverlayPlacement({ getWindow, load, save, now = Date.now }) {
  let asked = null; // o tamanho pedido; null: o inicial do modo salvo
  let last = null; // o último retângulo pedido
  let dragged = -Infinity; // hora do último passo do arrasto
  let grabbed = null; // onde a janela estava quando o arrasto começou
  let home = null; // o lugar escolhido nesta sessão: { x, y, corner, display }

  function window() {
    const win = getWindow();
    return win && !win.isDestroyed() ? win : null;
  }
  const dragging = () => now() - dragged < DRAG_MS;

  function mode() {
    const saved = load().mode;
    return MODES.includes(saved) ? saved : 'extended';
  }

  const size = () => asked ?? SIZES[mode()];

  function place() {
    if (home) return home;
    const saved = load();
    const corner = CORNERS.includes(saved.corner) ? saved.corner : null;
    // Sem canto, com o tamanho mínimo: o inicial do modo, maior que o conteúdo, empurraria para cima quem estava embaixo.
    const bounds = startBounds(saved, corner ? size() : MIN);
    home = { x: bounds.x, y: bounds.y, corner, display: relativePosition(bounds).display };
    return home;
  }

  const position = (win) => {
    const [x, y] = win.getPosition();
    return { x, y };
  };

  // Onde a janela deve estar agora. No meio do arrasto, onde o jogador a pôs: ela não foge da mão dele.
  function current() {
    const win = window();
    if (win && dragging()) return { ...position(win), ...size() };
    return startBounds(place(), size());
  }

  // O lugar é onde a janela está: se o Windows ou outro programa a moveu (escala trocada, por exemplo), a que não está num
  // canto fica onde a puseram. No meio do arrasto, ainda não: o Esc pode desfazê-lo.
  function follow(win) {
    if (dragging() || !last) return;
    const at = position(win);
    if (!close(at, last, ['x', 'y'])) home = { ...place(), ...at };
  }

  function apply() {
    const win = window();
    if (!win) return;
    // Minimizada, o Windows gravaria isto como a posição restaurada: aplica quando ela voltar.
    if (win.isMinimized()) return;
    follow(win);
    const next = current();
    const still = last && sized(last, next) && close(position(win), next, ['x', 'y']);
    last = next;
    if (!still) win.setBounds(next);
  }

  // Monitor ou escala mudou, ou o jogador pediu o overlay de volta. Se o lugar escolhido não existe mais, o novo é onde coube.
  function settle() {
    const win = window();
    if (!win) return;
    apply();
    if (!last) return;
    const { corner, x, y } = place();
    if (corner) home = { ...home, display: relativePosition(last).display };
    else if (!close(fitted({ x, y, ...MIN }), { x, y }, ['x', 'y'])) home = { ...home, x: last.x, y: last.y };
  }

  return {
    mode,
    start: () => (last = current()), // a janela nasce aqui
    screenChanged: settle,
    // Retângulo que o overlay-visibility.cjs vai pôr para devolver o clique, sem tirar a janela do lugar.
    resting() {
      const win = window();
      if (win) follow(win);
      return (last = current());
    },
    setMode(next) {
      if (!MODES.includes(next)) return false;
      save({ mode: next });
      asked = SIZES[next];
      apply();
      return true;
    },
    // Tamanho que o conteúdo pede (a página mede).
    fit(width, height) {
      if (!Number.isFinite(width) || !Number.isFinite(height)) return;
      asked = { width: clamp(width, MIN.width, MAX.width), height: clamp(height, MIN.height, MAX.height) };
      apply();
    },
    setCorner(corner) {
      const win = window();
      if (!win || !CORNERS.includes(corner)) return;
      dragged = -Infinity;
      // No monitor onde o overlay está.
      const { display } = win.isMinimized() ? place() : relativePosition(win.getBounds()); // minimizada, o Windows a põe longe
      const next = startBounds({ ...place(), corner, display }, size());
      home = { corner, display, x: next.x, y: next.y };
      save({ corner, x: next.x, y: next.y, ...relativePosition(next) });
      apply();
    },
    willMove() {
      const win = window();
      if (!dragging()) grabbed = win && position(win); // a posição lida: em 125% ela pode diferir 1 px da pedida
      dragged = now();
    },
    // Fim do arrasto: o lugar passa a ser este (sem canto), inteiro na tela. Arrasto cancelado (Esc) não muda nada.
    moved() {
      dragged = -Infinity;
      const win = window();
      if (!win) return;
      const at = position(win);
      last = last && { ...last, ...at }; // a janela está onde a soltaram, e o lugar é decidido aqui
      if (grabbed && at.x === grabbed.x && at.y === grabbed.y) return apply();
      const placed = fitted({ ...at, ...size() });
      home = { x: placed.x, y: placed.y, corner: null, display: relativePosition(placed).display };
      save({ corner: null, x: placed.x, y: placed.y, ...relativePosition(placed) });
      apply();
    },
    // Esticado pela borda: o tamanho é o da página, e o lugar é o de antes.
    resized() {
      const win = window();
      if (win) win.setBounds(current());
    },
    // Traz para a tela, aconteça o que acontecer ("Mostrar o overlay", segunda abertura do app).
    bringBack() {
      dragged = -Infinity;
      settle();
    },
    // W6: escala da tela e se o overlay existe e está inteiro numa delas (o que a página ocupa, não a sobra da janela).
    check(visible) {
      const win = window();
      const bounds = win && { ...position(win), ...size() };
      const display = bounds ? screen.getDisplayMatching(bounds) : screen.getPrimaryDisplay();
      return {
        scale: display.scaleFactor,
        displays: screen.getAllDisplays().length,
        overlay_visible: Boolean(bounds) && visible,
        overlay_on_screen: Boolean(bounds) && onScreen(bounds, display.workArea),
      };
    },
  };
}

module.exports = { MAX, MIN, MODES, SIZES, createOverlayPlacement };
