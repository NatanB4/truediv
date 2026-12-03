// Aviso da caixa com mapa: abre o mapa na sessão ativa e leva o foco ao controle que resolve
// ("Escolher a base" ou o primeiro recorte a rotular), no painel "Conferir o lucro".
import { nextTick } from 'vue';

const NOTICE_TARGETS = { base: '[data-focus="choose-base"]', label: '[aria-label^="Item não lido"]' };

export async function openNoticeRun(run, action, { view, sessions, mapsRange, selected }) {
  if (!run) return;
  [view.value, sessions.choice.value, mapsRange.value] = ['maps', 'active', 'all'];
  await nextTick(); // a troca de período recarrega o histórico e limpa a seleção: escolhe depois
  selected.value = `${run.started_at}|${run.seed}`;
  const selector = NOTICE_TARGETS[action];
  for (let tries = 0; selector && tries < 20; tries += 1) {
    const target = document.querySelector(selector); // o painel chega com a resposta do run_check
    if (target) {
      target.scrollIntoView({ block: 'center' });
      target.focus();
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
}
