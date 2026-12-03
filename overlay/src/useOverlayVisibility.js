import { onBeforeUnmount, onMounted, ref } from 'vue';

export function useOverlayVisibility(api) {
  const visible = ref(false);
  let unsubscribe;
  let active = true;
  onMounted(async () => {
    let updated = false;
    unsubscribe = api.onOverlayVisibility?.((shown) => {
      updated = true;
      visible.value = shown;
    });
    const initial = await api.getOverlayVisible?.();
    if (active && !updated && typeof initial === 'boolean') visible.value = initial;
  });
  onBeforeUnmount(() => {
    active = false;
    unsubscribe?.();
  });
  return visible;
}
