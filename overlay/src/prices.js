// Fonte do valor usado em cada item (preço comunitário). `item.source` é a gravada com a pilha
// na hora da leitura (overlay/src/quotes.js), não o modo de preço de agora.
export function isCommunity(item) {
  return item?.source === 'community' || item?.source === 'community_only';
}

export function votesText(votes) {
  const n = Number(votes) || 0;
  return n === 1 ? '1 voto' : `${n.toLocaleString('pt-BR')} votos`;
}

// De onde veio a faixa baixa/média/alta (a média é sempre o poe.ninja).
export const RANGE_SOURCE_TEXT = {
  ggg_exchange: 'faixa da Currency Exchange da GGG',
  ninja_confidence: 'faixa pela confiança do poe.ninja',
};

export function hasRange(item) {
  return item?.low != null && item?.mid != null && item?.high != null;
}
