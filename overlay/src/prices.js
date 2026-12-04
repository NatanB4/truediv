import { t } from './i18n/index.js';
// Source of the value used for each item (community price). `item.source` is the source saved with the stack
// at read time (overlay/src/quotes.js), independent of the current pricing mode.
export function isCommunity(item) {
  return item?.source === 'community' || item?.source === 'community_only';
}

export function votesText(votes) {
  return t('prices.votes', { count: Number(votes) || 0 });
}

// Where the low/mid/high range came from (the middle is always poe.ninja).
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
