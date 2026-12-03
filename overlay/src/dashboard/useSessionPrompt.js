// O que cada clique da pergunta da sessão faz (SessionPrompt.vue). As decisões são puras (engineTexts.js, sessionPromptView);
// aqui ficam as travas: um clique por resposta, e nenhum clique ou Esc em voo responde a um motor que acabou de voltar.
import { computed, ref, watch } from 'vue';
import { sessionPromptView } from '../engineTexts.js';
import { createClickGuard, createPending } from './clickGuard.js';

// `engine` e `restarting`: funções que leem o estado atual. `emit`: 'answer' | 'dismiss'.
export function useSessionPrompt({ engine, restarting, emit, guard = createClickGuard(), timers = globalThis }) {
  const remember = ref(false);
  // M8 (QA de abuso da interface): a trava sai quando o motor fecha a pergunta (o diálogo some) ou, sem resposta em 8 s, para tentar de novo.
  const waiting = ref(false);
  const pending = createPending({ timeoutMs: 8000, onTimeout: () => (waiting.value = false), timers });
  const view = computed(() => sessionPromptView(engine(), { waiting: waiting.value, restarting: restarting() }));

  // A pergunta que (re)abre embaixo do cursor: o 2º clique do "Agora não" de antes cairia no "Continuar" desta.
  guard.hold();

  function release() {
    pending.done();
    waiting.value = false;
  }
  // O botão troca de função na mesma posição: o clique que já vinha não vale para a nova. A resposta que o motor anterior
  // não chegou a receber também não trava a próxima.
  watch(
    () => view.value.proceed.action,
    () => {
      guard.hold();
      release();
    },
    { flush: 'sync' },
  );

  function answer(choice) {
    if (!engine().ready || guard.blocked() || !pending.start()) return;
    waiting.value = true;
    emit('answer', choice, remember.value);
  }
  function proceed() {
    if (view.value.proceed.action === 'continue') answer('continue');
    else if (!guard.blocked()) emit('dismiss');
  }
  return { remember, view, proceed, startNew: () => answer('new'), release };
}
