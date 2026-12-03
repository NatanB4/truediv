// Onde o overlay fica: sempre inteiro dentro da área útil de uma tela. Posição salva de um monitor que saiu, janela que
// cresceu (modo, configurações abertas, fonte maior) ou arrastada para fora voltam para dentro. Só contas, em DIP.
const { screen } = require('electron');

// Posição inicial padrão: canto superior esquerdo da tela principal, com folga.
function defaultPosition() {
  const area = screen.getPrimaryDisplay().workArea;
  return { x: area.x + 24, y: area.y + 160 };
}

// Retângulo `bounds` deslocado para caber na área útil da tela mais próxima; maior que ela, fica do tamanho dela.
function fitted(bounds) {
  const area = screen.getDisplayMatching(bounds).workArea;
  const width = Math.min(bounds.width, area.width);
  const height = Math.min(bounds.height, area.height);
  const x = Math.min(Math.max(bounds.x, area.x), area.x + area.width - width);
  const y = Math.min(Math.max(bounds.y, area.y), area.y + area.height - height);
  return { x, y, width, height };
}

// Posição por monitor (item 9 do parecer v2): o monitor e o deslocamento dentro da área útil
// dele. Trocar a ordem dos monitores ou a resolução não joga o overlay para outro lugar.
function relativePosition(bounds) {
  const display = screen.getDisplayMatching(bounds);
  return { display: display.id, dx: bounds.x - display.workArea.x, dy: bounds.y - display.workArea.y };
}

const finite = (value) => (Number.isFinite(value) ? value : null);
const savedDisplay = (saved) => screen.getAllDisplays().find((d) => d.id === saved.display) || null;

function fromRelative(saved, size) {
  const display = savedDisplay(saved);
  if (!display || finite(saved.dx) === null || finite(saved.dy) === null) return null;
  return fitted({ x: display.workArea.x + saved.dx, y: display.workArea.y + saved.dy, ...size });
}

// Canto escolhido: o overlay fica preso a ele em qualquer tamanho. Sem canto, a posição salva no monitor de antes; sem ele,
// a posição absoluta; sem nada, a padrão.
function startBounds(saved, size) {
  const valid = finite(saved.x) !== null && finite(saved.y) !== null;
  const origin = valid ? { x: saved.x, y: saved.y } : defaultPosition();
  if (CORNERS.includes(saved.corner)) return cornerBounds(savedDisplay(saved) || screen.getDisplayMatching({ ...origin, ...size }), size, saved.corner);
  return fromRelative(saved, size) || fitted({ ...origin, ...size });
}

// Botões de canto (alternativa a arrastar, WCAG 2.5.7), com 24 px de margem.
const MARGIN = 24;
const CORNERS = ['top-left', 'top-right', 'bottom-left', 'bottom-right', 'center'];
function cornerBounds(display, { width, height }, corner) {
  const area = display.workArea;
  const left = area.x + MARGIN;
  const right = area.x + area.width - width - MARGIN;
  const top = area.y + MARGIN;
  const bottom = area.y + area.height - height - MARGIN;
  const x = corner === 'center' ? area.x + Math.round((area.width - width) / 2) : corner.endsWith('left') ? left : right;
  const y = corner === 'center' ? area.y + Math.round((area.height - height) / 2) : corner.startsWith('top') ? top : bottom;
  // Maior que a tela: cortado nela, sem passar para o monitor vizinho.
  const clip = (value, start, length, size) => Math.min(Math.max(value, start), start + Math.max(0, length - size));
  return {
    x: clip(x, area.x, area.width, width),
    y: clip(y, area.y, area.height, height),
    width: Math.min(width, area.width),
    height: Math.min(height, area.height),
  };
}

// O retângulo está inteiro na área útil? Em 125% e 150%, o Electron devolve até 2 px a mais do que o pedido.
const ROUNDING = 2;
function onScreen(bounds, area) {
  return (
    bounds.x >= area.x - ROUNDING &&
    bounds.y >= area.y - ROUNDING &&
    bounds.x + bounds.width <= area.x + area.width + ROUNDING &&
    bounds.y + bounds.height <= area.y + area.height + ROUNDING
  );
}

module.exports = { CORNERS, ROUNDING, cornerBounds, fitted, onScreen, relativePosition, startBounds };
