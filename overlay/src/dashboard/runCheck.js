// O que o "Conferir o lucro" (RunCheck.vue) diz do mapa.
import { RATE_WAITING, inSeal } from '../coverage.js';

export const checkLevel = (run) => run.confidence?.level || 'firm';
// Firme de verdade: o que espera a volta ainda não é (a regra do selo, com o nível já resolvido).
const isFirm = (run) => checkLevel(run) === 'firm' && inSeal({ state: run.state, confidence: { level: checkLevel(run) } });

const TITLE = { firm: 'Lucro firme', approx: 'Estimado (~)', unknown: 'Incompleto (?)' };
export const checkTitle = (run) => (checkLevel(run) === 'firm' && !isFirm(run) ? RATE_WAITING : TITLE[checkLevel(run)]);

// A linha do mapa sem motivo nenhum a listar e com a base escolhida pelo jogador.
export function checkNote(run) {
  if (!run.confidence?.manual_base) return '';
  return isFirm(run) ? 'Lucro firme com a base escolhida à mão.' : 'Base escolhida à mão.';
}
