// Liga o estado do motor (L16) a uma tela: último engine_status do processo principal, hora do
// último state e um relógio de 1 s para notar o motor que parou de falar sem avisar. A leitura da
// mensagem é pura (engineMessageStep, em engineHealth.js), testada em tools/engine_recovery_test.mjs e engine_order_test.mjs.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { ENGINE_UNKNOWN, engineMessageStep, engineProblem, restartLeft } from './engineHealth.js';

export function useEngineHealth(live, { onRecovered = () => {} } = {}) {
  const status = ref(ENGINE_UNKNOWN);
  const lastStateAt = ref(0);
  const now = ref(Date.now());
  let timer = null;

  // Chamar em cada mensagem do motor (antes de qualquer `return` do handler da tela).
  function onMessage(message) {
    if (message.type !== 'engine_status' && message.type !== 'state' && message.type !== 'db_wait') return;
    const { next, recovered } = engineMessageStep(status.value, message, Date.now());
    status.value = next;
    now.value = Date.now();
    if (message.type === 'state') lastStateAt.value = now.value;
    if (recovered) onRecovered(); // motor novo: as telas pedem de novo o que só pediam ao abrir
  }

  onMounted(() => (timer = setInterval(() => (now.value = Date.now()), 1000)));
  onBeforeUnmount(() => clearInterval(timer));

  const problem = computed(() =>
    engineProblem(
      {
        alive: live.alive,
        health: live.health,
        engineStatus: status.value.status,
        engineDetail: status.value.detail,
        dbWait: status.value.dbWait,
        lastStateAt: lastStateAt.value,
      },
      now.value,
    ),
  );
  // M2 (QA de abuso da interface): o supervisor desistiu: a tela oferece "Tentar de novo" (nunca no banco que não abre).
  const gaveUp = computed(() => status.value.gaveUp);
  // Contagem regressiva de verdade até a próxima tentativa (segundos; null sem tentativa marcada).
  const restartIn = computed(() => restartLeft(status.value.restartAt, now.value));
  return { status, problem, onMessage, gaveUp, restartIn };
}
