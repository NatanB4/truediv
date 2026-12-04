// Where the overlay stays: always fully inside the work area of one display. A saved position on a disconnected monitor, a window that
// grew (mode, open settings, larger font), or a window dragged off-screen moves back inside. Only arithmetic, in DIP.
const { screen } = require('electron');

// Default initial position: top-left corner of the primary display, with a margin.
function defaultPosition() {
  const area = screen.getPrimaryDisplay().workArea;
  return { x: area.x + 24, y: area.y + 160 };
}

// `bounds` rectangle moved to fit in the nearest display's work area. If larger than the work area, shrink it to fit.
function fitted(bounds) {
  const area = screen.getDisplayMatching(bounds).workArea;
  const width = Math.min(bounds.width, area.width);
  const height = Math.min(bounds.height, area.height);
  const x = Math.min(Math.max(bounds.x, area.x), area.x + area.width - width);
  const y = Math.min(Math.max(bounds.y, area.y), area.y + area.height - height);
  return { x, y, width, height };
}

// Per-monitor position (item 9 of the v2 review): the monitor and offset inside its
// work area. Changing monitor order or resolution does not displace the overlay.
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

// Selected corner: the overlay stays anchored to it at any size. With no corner, use the saved position on the previous monitor; without it,
// use the absolute position; without either, use the default.
function startBounds(saved, size) {
  const valid = finite(saved.x) !== null && finite(saved.y) !== null;
  const origin = valid ? { x: saved.x, y: saved.y } : defaultPosition();
  if (CORNERS.includes(saved.corner)) return cornerBounds(savedDisplay(saved) || screen.getDisplayMatching({ ...origin, ...size }), size, saved.corner);
  return fromRelative(saved, size) || fitted({ ...origin, ...size });
}

// Corner buttons (alternative to dragging, WCAG 2.5.7), with a 24 px margin.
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
  // Larger than the display: clip to it without crossing into the neighboring monitor.
  const clip = (value, start, length, size) => Math.min(Math.max(value, start), start + Math.max(0, length - size));
  return {
    x: clip(x, area.x, area.width, width),
    y: clip(y, area.y, area.height, height),
    width: Math.min(width, area.width),
    height: Math.min(height, area.height),
  };
}

// Does the rectangle fit fully in the work area? At 125% and 150%, Electron returns up to 2 px more than requested.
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
