import { t } from './i18n/index.js';
// Fonte do valor usado em cada item (preço comunitário). `item.source` é a gravada com a pilha
// na hora da leitura (overlay/src/quotes.js), não o modo de preço de agora.
export function isCommunity(item) {
  return item?.source === 'community' || item?.source === 'community_only';
}

export function votesText(votes) {
  return t('prices.votes', { count: Number(votes) || 0 });
}

// De onde veio a faixa baixa/média/alta (a média é sempre o poe.ninja).
export const RANGE_SOURCE_TEXT = {
  get ggg_exchange() {
    return t('prices.gggCurrencyExchangeRange');
  },
  get ninja_confidence() {
    return t('prices.rangeBasedPoeNinjaConfidence');
  },
};

export function hasRange(item) {
  return item?.low != null && item?.mid != null && item?.high != null;
}
