import { computed, ref } from 'vue';

export const DATABASE_RECOVERY = Symbol('database recovery');

export function useDatabaseRecovery(api, status) {
  const problem = computed(() => status.value.recovery);
  const detail = computed(() => status.value.detail);
  const busy = ref(null);
  const failure = ref(null);

  async function run(action) {
    if (busy.value || !problem.value) return;
    busy.value = action;
    failure.value = null;
    try {
      const result = await api.recoverDatabase(action);
      if (!['done', 'cancelled'].includes(result?.status)) failure.value = result?.reason ?? 'dashboard.recovery.failed';
    } catch {
      failure.value = 'dashboard.recovery.failed';
    } finally {
      busy.value = null;
    }
  }

  return { problem, detail, busy, failure, run, openRelease: () => api.openLatestRelease() };
}
