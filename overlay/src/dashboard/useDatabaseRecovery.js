import { computed, ref } from 'vue';

export const DATABASE_RECOVERY = Symbol('database recovery');

export function useDatabaseRecovery(api, status) {
  const problem = computed(() => status.value.recovery);
  const detail = computed(() => status.value.detail);
  const busy = ref(null);
  const failed = ref(false);

  async function run(action) {
    if (busy.value || !problem.value) return;
    busy.value = action;
    failed.value = false;
    try {
      const result = await api.recoverDatabase(action);
      failed.value = !['done', 'cancelled'].includes(result?.status);
    } catch {
      failed.value = true;
    } finally {
      busy.value = null;
    }
  }

  return { problem, detail, busy, failed, run, openRelease: () => api.openLatestRelease() };
}
