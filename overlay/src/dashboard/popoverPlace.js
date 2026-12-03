// Onde o popover do ⓘ abre (coordenadas da janela). `box`: o botão; `size`: o painel; `view`: a janela; `keep`: o que ele não
// pode tapar (o número que explica), ou null. Retângulos { left, top, right, bottom }.
const GAP = 6;
const MARGIN = 8;

const clamp = (value, low, high) => Math.max(low, Math.min(value, high));
const overlaps = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;

// Abaixo do botão; sem espaço, acima.
function nearButton(box, size, view) {
  const left = Math.min(Math.max(MARGIN, (box.left + box.right) / 2 - size.width / 2), view.width - size.width - MARGIN);
  const below = box.bottom + GAP;
  const top = below + size.height > view.height - MARGIN ? Math.max(MARGIN, box.top - GAP - size.height) : below;
  return { left, top };
}

// Com `keep`: abaixo dele, à direita ou à esquerda, o primeiro que cabe inteiro na janela. Nenhum cabe: junto do botão.
export function placePopover({ box, size, view, keep = null }) {
  const near = nearButton(box, size, view);
  const rect = ({ left, top }) => ({ left, top, right: left + size.width, bottom: top + size.height });
  if (!keep || !overlaps(rect(near), keep)) return near;
  const block = { left: Math.min(box.left, keep.left), right: Math.max(box.right, keep.right), bottom: Math.max(box.bottom, keep.bottom) };
  const side = clamp(box.top, MARGIN, Math.max(MARGIN, view.height - MARGIN - size.height));
  const spots = [
    { left: near.left, top: block.bottom + GAP },
    { left: block.right + GAP, top: side },
    { left: block.left - GAP - size.width, top: side },
  ];
  const fits = ({ left, top, right, bottom }) => left >= MARGIN && top >= MARGIN && right <= view.width - MARGIN && bottom <= view.height - MARGIN;
  return spots.find((spot) => fits(rect(spot))) || near;
}
