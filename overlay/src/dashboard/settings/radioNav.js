// Navegação por setas e Home/End compartilhada pelos grupos role="radiogroup".
export function handleRadioKey(event, keys, current, select, container) {
  if (!keys.length) return;
  const isPrev = event.key === 'ArrowLeft' || event.key === 'ArrowUp';
  const isNext = event.key === 'ArrowRight' || event.key === 'ArrowDown';
  let index = -1;
  if (isPrev || isNext) {
    const activeIndex = keys.indexOf(current);
    const base = activeIndex >= 0 ? activeIndex : 0;
    index = (base + (isNext ? 1 : -1) + keys.length) % keys.length;
  } else if (event.key === 'Home') {
    index = 0;
  } else if (event.key === 'End') {
    index = keys.length - 1;
  } else {
    return;
  }
  event.preventDefault();
  select(keys[index]);
  container?.querySelectorAll('[role="radio"]')?.[index]?.focus();
}
