// Formatação compartilhada pelos componentes do overlay.
// Tempo parado (resumo, média, recibo) com unidade, para não ler "29:57" como 29 h:
// "45 s", "29 min 57 s" abaixo de 1 h e "7 h 05 min" a partir de 1 h. O relógio 00:00
// (`duration`) fica só no que corre ao vivo e na coluna Duração das tabelas.
const finite = (value) => (Number.isFinite(Number(value)) ? Number(value) : 0);
// Número que dá para escrever por extenso: finito e abaixo de onde o `toFixed` vira notação exponencial (1e21).
const WRITABLE = 1e15;
export const writable = (value) => Number.isFinite(value) && Math.abs(value) < WRITABLE;

export function durationWords(seconds) {
  const total = Math.max(0, Math.round(finite(seconds)));
  if (total < 60) return `${total} s`;
  if (total < 3600) {
    const s = total % 60;
    return `${Math.floor(total / 60)} min${s ? ` ${s} s` : ''}`;
  }
  const minutes = Math.round(total / 60);
  return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, '0')} min`;
}

export function duration(seconds) {
  const total = Math.max(0, Math.floor(finite(seconds)));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const pad = (n) => String(n).padStart(2, '0');
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

// Sem valor (null ou undefined) é 0.00; o que não dá para escrever (Infinity, NaN, texto, 1e300) é "—", nunca "0.00".
export function div(value) {
  const n = Number(value ?? 0);
  if (!writable(n)) return '—';
  if (Math.abs(n) >= 100) return n.toFixed(0);
  if (Math.abs(n) >= 10) return n.toFixed(1);
  // Abaixo de 0,1 div mostra duas casas significativas (Exalted 0.0025, não 0.00).
  // Menor que a 6ª casa é resto de soma: 0.00.
  if (Math.abs(n) >= 5e-7 && Math.abs(n) < 0.1) return n.toFixed(Math.min(6, 1 - Math.floor(Math.log10(Math.abs(n)))));
  return n.toFixed(2);
}

// Lucro com sinal explícito (+15.4 / −0.35, com U+2212): não depende só da cor.
export function signed(value) {
  const n = Number(value ?? 0);
  if (!writable(n)) return '—';
  const text = div(Math.abs(n));
  if (Number(text) === 0) return text;
  return `${n < 0 ? '−' : '+'}${text}`;
}

// Taxa por tempo só faz sentido depois de um mínimo de mapa: antes disso o
// número explode (7 div em 7 s = 3.600 div/h). Abaixo do mínimo: null → "—".
export const MIN_RATE_SECONDS = 60;
export const RATE_PENDING = 'Calculando: precisa de 1 min de mapa';

export function perTime(value, seconds, factor = 3600) {
  const rate = seconds >= MIN_RATE_SECONDS ? (value / seconds) * factor : null;
  return Number.isFinite(rate) ? rate : null;
}

export function rateText(value) {
  return value == null ? '—' : div(value);
}

// Taxa de lucro com sinal, igual em toda parte (veredito, barras, tabelas e overlay):
// 0 casas a partir de 100, 1 casa a partir de 1, 2 casas abaixo disso.
export function signedRate(value) {
  const n = Number(value);
  if (value == null || !writable(n)) return '—';
  const abs = Math.abs(n);
  const text = abs.toFixed(abs >= 100 ? 0 : abs >= 1 ? 1 : 2);
  if (Number(text) === 0) return text;
  return `${n < 0 ? '\u2212' : '+'}${text}`;
}

export const LOOT_TIP = 'Abra o inventário no Hideout e espere a confirmação da base antes de entrar no mapa. Na volta, o TrueDiv compara as duas leituras.';
export const STALE_BASELINE = 'Base antiga. O loot pode incluir itens que já estavam no inventário.';

// Aviso da base velha; numa run com várias entradas diz quais.
export function staleText(run) {
  const stale = run?.stale_entries || [];
  if (!stale.length) return '';
  if (run.entries <= 1) return STALE_BASELINE;
  const label = stale.length > 1 ? `Entradas ${stale.join(', ')}` : `Entrada ${stale[0]}`;
  return `${label}: ${STALE_BASELINE.charAt(0).toLowerCase()}${STALE_BASELINE.slice(1)}`;
}

export function entriesText(entries) {
  return `${entries} entradas (mesmo mapa)`;
}

// Data da cotação (ISO com fuso) no fuso do usuário: "25/11 14:32".
const QUOTE_TIME = new Intl.DateTimeFormat('pt-BR', {
  timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  day: '2-digit',
  month: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
});

export function quoteTime(iso) {
  const date = iso ? new Date(iso) : null;
  return date && !Number.isNaN(date.getTime()) ? QUOTE_TIME.format(date).replace(',', '') : 'sem cotação';
}
