// Regras do guia da primeira sessão (docs/mascote-guia.md), puras: testes em
// tools/mascot_guide_test.mjs. O componente fica em dashboard/MascotGuide.vue.
import { GUIDE_STEPS } from './mascot-texts.js';

export const GUIDE_LENGTH = GUIDE_STEPS.length;

// Abre agora? Nunca vazio de mascote, nunca no mapa, nunca com o guia já concluído.
export function guideCanRun({ guide, showMascot, location }) {
  return showMascot && guide !== 'done' && location !== 'map';
}

// Próxima posição: [passo, balão] ou null no fim.
export function guideNext(step, line) {
  const lines = GUIDE_STEPS[step]?.lines.length || 0;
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
  return guideNext(step, line) ? 'Próximo' : 'Concluir';
}
