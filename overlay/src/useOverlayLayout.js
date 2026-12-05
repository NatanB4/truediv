import { onBeforeUnmount } from 'vue';
import { useOverlayPointer } from './useOverlayPointer.js';

const EDGE = 2; // One pixel of padding for the shadow on each side.
const MIN_HEIGHT = 40; // Main process fit-size leaves extra room under a short minimal bar.

export function useOverlayLayout(api, root, read) {
  const pointer = useOverlayPointer(api, () => ({
    ...read(),
    windowBottom: root.value ? Math.max(MIN_HEIGHT, Math.ceil(root.value.scrollHeight + EDGE)) : 0,
  }));

  function fit() {
    const element = root.value;
    if (!element) return;
    if (read().settingsOpen) api.fitSize(Math.max(325, element.scrollWidth), 460);
    else api.fitSize(element.scrollWidth + EDGE, element.scrollHeight + EDGE);
  }

  function syncLayout() {
    fit();
    pointer.send();
  }

  let observer;
  function observe(onBar) {
    window.addEventListener('mousemove', pointer.onMouseMove);
    // The main process sees enter and leave even when the drag bar swallows DOM events.
    api.onOverlayHover((inside) => (inside ? (pointer.hovered.value = true) : pointer.leave()));
    api.onOverlayBar(onBar);
    pointer.send();
    if (!root.value) return;
    observer = new ResizeObserver(syncLayout);
    observer.observe(root.value);
  }
  onBeforeUnmount(() => {
    window.removeEventListener('mousemove', pointer.onMouseMove);
    observer?.disconnect();
    api.setPointer({ on: false });
  });

  return { hovered: pointer.hovered, sendPointer: pointer.send, fit, syncLayout, observe };
}
