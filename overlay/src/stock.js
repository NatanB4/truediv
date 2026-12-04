import { isSingular, t } from './i18n/index.js';
// Stock for N maps (state.map_stock, truediv/map_stock.py): how many maps the active strategy can
// still fund with the latest complete inventory read. Without a complete,
// fresh read, there is no number: the text asks for a read instead of showing stale stock.

const plural = (n, one, many) => (isSingular(n) ? one : many);

// Name one item; with more than one, show the first and "N more" (dashboard detail lists them all).
function names(list) {
  if (list.length <= 1) return list.join('');
  return t('dashboard.stock.moreItems', { first: list[0], remaining: list.length - 1 });
}

// { text, short, tone, detail } for the overlay, or null without a strategy containing a catalog item.
// tone: 'good' (surplus), 'warn' (only 1 map left), 'bad' (missing item), 'quiet' (no number).
export function stockView(stock) {
  if (!stock || !Array.isArray(stock.items) || !stock.items.length) return null;
  const unchecked = stock.unchecked?.length ? t('dashboard.stock.uncheckedOutsideCatalog', { value1: stock.unchecked.join(', ') }) : '';
  const detail = [t('dashboard.stock.strategyCountsInventoryStash', { value1: stock.profile || t('dashboard.stock.active') }), unchecked]
    .filter(Boolean)
    .join(' ');
  if (stock.maps == null) {
    return { text: t('dashboard.stock.stockOpenInventoryHideoutCount'), short: t('dashboard.stock.stockCaptured'), tone: 'quiet', detail };
  }
  const short = names(stock.short || []);
  if (stock.maps === 0) {
    return { text: t('dashboard.stock.enoughStockAnotherMapNeed', { short }), short: t('dashboard.stock.need', { short }), tone: 'bad', detail };
  }
  const maps = t('dashboard.stock.enough', { maps: stock.maps, value2: plural(stock.maps, t('common.map'), t('common.maps')) });
  return {
    text: t('dashboard.stock.short', { maps, short }),
    short: maps,
    tone: stock.maps === 1 ? 'warn' : 'good',
    detail,
  };
}

// Dashboard rows: one per strategy item, with stock and how many maps it funds.
export function stockRows(stock) {
  if (!stock || !Array.isArray(stock.items)) return [];
  const known = stock.maps != null;
  return stock.items.map((item) => ({
    id: item.id,
    name: item.name,
    need: item.need,
    have: known ? item.have : null,
    maps: known ? item.maps : null,
    limiting: known && (stock.short || []).includes(item.name),
  }));
}
