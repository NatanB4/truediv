// Regras do guia da primeira sessão (docs/mascote-guia.md): testes em
// tools/mascot_guide_test.mjs. O componente fica em dashboard/MascotGuide.vue.
import { t } from './i18n/index.js';
import { GUIDE_STEPS } from './mascot-texts.js';
import { mascotVisible } from './mascot-visibility.js';

export const GUIDE_LENGTH = GUIDE_STEPS.length;

export function guideCanRun({ guide, location, sessionId }) {
  return guide !== 'done' && location !== 'map' && Number.isInteger(sessionId);
}

// A primeira sessão conta mesmo com a dashboard fechada. A pergunta de abertura ainda não confirma a sessão.
export function trackGuideSession(settings, { session_info, session_prompt }) {
  const id = session_info?.id;
  if (session_prompt || !Number.isInteger(id)) return;
  settings.mascotFirstSessionId ??= settings.guideSessionId ?? id;
  if (id !== settings.mascotFirstSessionId) settings.mascotFirstSessionEnded = true;

  // Se o guia já abriu, a sessão em que ele estava também define quando encerrá-lo.
  if (settings.guide !== 'done' && settings.guideSessionId != null && id !== settings.guideSessionId) {
    settings.guide = 'done';
    settings.guideStep = 0;
  }
}

const GUIDE_WITHOUT_MASCOT = {
  hello: ['mascot.guide.text.hello.1', 'mascot.guide.text.hello.2'],
  loot: ['mascot.guide.text.loot.1'],
  trust: ['mascot.guide.text.trust.1'],
  hide: ['mascot.guide.text.hide.1', 'mascot.guide.text.hide.2'],
};

export function guideLine(settings, sessionId, step, line) {
  const entry = GUIDE_STEPS[step];
  const plainKey = mascotVisible(settings, sessionId) ? null : GUIDE_WITHOUT_MASCOT[entry.id]?.[line];
  return t(plainKey ?? entry.lineKeys[line]);
}

// Próxima posição: [passo, balão] ou null no fim.
export function guideNext(step, line) {
  const lines = GUIDE_STEPS[step]?.lineKeys.length || 0;
  if (line + 1 < lines) return [step, line + 1];
  if (step + 1 < GUIDE_LENGTH) return [step + 1, 0];
  return null;
}

// Elemento apontado: `data-guide` do balão, com o substituto quando o alvo não existe na tela.
export function guideTarget(step, line, exists = () => true) {
  const entry = GUIDE_STEPS[step];
  const target = entry?.targets[line] ?? null;
  if (target && !exists(target) && entry.fallback && exists(entry.fallback)) return entry.fallback;
  return target && exists(target) ? target : null;
}

// Rótulo do botão principal.
export function guideNextLabel(step, line) {
  return guideNext(step, line) ? t('dashboard.mascot.next') : t('dashboard.mascot.finish');
}
