// Taxa por hora com pouco tempo de mapa (item 16 do parecer v2): uma taxa extrapolada de
// poucos minutos não pode parecer número firme. Abaixo de 5 min, "—"; de 5 a 10 min, "~".
import { mapRate } from './coverage.js';
import { signedRate, writable } from './format.js';

export const RATE_MIN_SECONDS = 300;
export const RATE_FIRM_SECONDS = 600;
export const TOO_SHORT = 'Pouco tempo para a taxa';

// Mapas "?" fora de uma conta; vazio quando não há.
export const outText = (count) => (count > 0 ? `${count} ${count === 1 ? 'mapa' : 'mapas'} com lucro incompleto (?) fora da conta` : '');

// { text, title, state }: state = none (sem taxa), provisional (estimada) ou firm.
export function provisionalRate(value, seconds) {
  if (value == null || !writable(Number(value)) || !(seconds >= RATE_MIN_SECONDS)) return { text: '—', title: TOO_SHORT, state: 'none' };
  if (seconds < RATE_FIRM_SECONDS) return { text: `~${signedRate(value)}`, title: 'Taxa provisória: menos de 10 min de mapa', state: 'provisional' };
  return { text: signedRate(value), title: '', state: 'firm' };
}

// A taxa com a marca dos mapas da conta (G2): `level` é o que o motor manda em `rate_level` ou o que coverage.js soma.
// Com algum mapa "~", ela sai "~" (state = approx); pouco tempo (none e provisional) vale primeiro. `seconds` é o tempo
// dos mapas que estão na conta, não o de todos. `leftOut`: quantos "?" ficaram fora dela; sem taxa, o motivo são eles.
export function markedRate(value, seconds, level, leftOut = 0) {
  const rate = provisionalRate(value, seconds);
  if (rate.state === 'none' && leftOut > 0) return { ...rate, title: outText(leftOut) };
  if (rate.state !== 'firm' || level !== 'approx') return rate;
  return { text: `~${rate.text}`, title: 'Taxa estimada: o lucro de algum mapa da conta é estimado (~)', state: 'approx' };
}

// Mapa que ainda só tem o custo de entrada.
export const ENTRY_ONLY = { text: '—', title: 'Custo de entrada: o loot é lido na volta', state: 'none' };

// O Div/h de um mapa só como a tabela, o overlay e a barra mínima o escrevem. `shown`: o número na tela (a animação até o valor);
// o mapa "?" e o que espera a volta ficam "—" e dizem por quê.
export function mapRateText(run, shown) {
  if (!run) return markedRate(null);
  const { value, level, blocked } = mapRate(run);
  if (blocked) return { text: '—', title: blocked, state: 'none' };
  return markedRate(value == null ? null : (shown ?? value), run.seconds, level);
}
