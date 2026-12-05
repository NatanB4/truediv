import { categoryId } from './itemLabels.js';
import { t } from './i18n/index.js';
// Entry cost (N2): where each line's price came from, tablet uses, and the cached quotes
// a strategy's tablet or waystone can use in place of the entered price.

// Expanded catalog categories (truediv/unique_money.py) accepted as cached quotes.
export const CACHE_CATEGORIES = ['Tablets', 'Waystones'];
const CACHE_PREFIXES = ['tablet:', 'waystone:'];

// Engine limits (truediv/costs.py, QA C2): editor fields use them as `max`, and the draft shows neither
// Infinity nor a cost the engine would reject.
export const COST_LIMITS = { price: { div: 100000, ex: 100000000 }, quantity: 10000, uses: 1000 };
const LINE_CAP = 100000 * 1000 * 10000; // div per unit × quantity, the largest a line accepts

// Draft line cost, or null when the calculation is invalid (non-finite, negative, or above the limit).
export function lineTotal(unit, quantity) {
  const value = unit * quantity;
  return Number.isFinite(value) && value >= 0 && value <= LINE_CAP ? value : null;
}

// Component with a number in the wrong format or above the limit: either a strategy saved before the limit (the engine marks it
// `invalid` and keeps the finite value), or a newly entered value. It has no quote until corrected.
export function componentNeedsFix(component) {
  const within = (value, cap, min = 0) => typeof value === 'number' && Number.isFinite(value) && value >= min && value <= cap;
  if (!within(component.quantity, COST_LIMITS.quantity, 1)) return true;
  if (component.kind === 'catalog') return false;
  if (!within(component.price, COST_LIMITS.price[component.unit] ?? COST_LIMITS.price.div)) return true;
  return component.kind === 'tablet' && !within(component.uses, COST_LIMITS.uses, 1);
}

const SOURCES = {
  get catalog() {
    return t('common.costs.catalogPrice');
  },
  get cache() {
    return t('common.costs.cachedPrice');
  },
  get manual() {
    return t('common.costs.enteredPrice');
  },
};

// Price source for a line frozen on the map; null for costs saved before sources were recorded.
export function sourceText(line) {
  return SOURCES[line?.source] || null;
}

// "use 3 of 10" on a map's tablet line; null if it is not a tablet or has no count.
export function useText(line) {
  if (!line?.uses || !line.use) return null;
  return t('common.costs.tabletUse', { used: line.use, total: line.uses });
}

// Same key as the engine (truediv/costs.py: tablet_key) for the "tablet_new" command.
export function tabletKey(profileId, component) {
  return `${profileId}:${component.item_id || component.label}`;
}

// Uses the tablet is good for: the whole part, as in the engine (truediv/costs.py: whole_uses). An old strategy may
// have a decimal saved; the counter has always counted whole cycles.
const wholeUses = (component) => Math.max(1, Math.floor(Number(component.uses) || 1));

// Uses remaining on the current tablet, in the profile from the engine (uses_spent per tablet).
export function usesLeft(component) {
  const total = wholeUses(component);
  const spent = Math.min(total, Math.max(0, Number(component.uses_spent) || 0));
  return total - spent;
}

// Expanded catalog items that can supply quotes for tablets and waystones.
export function cacheCatalog(items) {
  return (items || []).filter((item) => CACHE_CATEGORIES.includes(categoryId(item.category)) && CACHE_PREFIXES.some((p) => item.id?.startsWith(p)));
}

// Price in div for a manual/tablet component: the cached quote if available, otherwise the entered price.
// An exalted price without the league's Ex/Div rate does not become the same number in divine: it stays 0 and
// `componentUnpriced` warns.
export function componentPrice(component, cached, exaltedPerDivine) {
  const quote = component.item_id ? cached?.get(component.item_id)?.value_divine : null;
  const rate = component.unit === 'ex' ? exaltedPerDivine : 1;
  const price = quote > 0 ? quote : rate > 0 ? (Number(component.price) || 0) / rate : 0;
  const perUse = component.kind === 'tablet' ? price / wholeUses(component) : price;
  return { perUse, fromCache: quote > 0 };
}

// Strategy component currently unpriced (W7): a catalog item without a quote, or an exalted price without
// the league's Ex/Div rate (quotes not yet loaded). Omitted from the cost, as in the engine
// (truediv/costs.py: price_profile); this differs from costing 0. `catalog`: Map id → catalog item.
export function componentUnpriced(component, catalog, cached, exaltedPerDivine) {
  if (componentNeedsFix(component)) return true;
  if (component.kind === 'catalog') return Boolean(component.item_id) && !(catalog?.get(component.item_id)?.value_divine > 0);
  if (component.item_id && cached?.get(component.item_id)?.value_divine > 0) return false;
  if (component.price === 0) return Boolean(component.item_id);
  return component.unit === 'ex' && !(exaltedPerDivine > 0);
}

// "2 items currently unpriced: excluded from cost (they do not cost 0)"; '' if none.
export function costUnpricedText(count) {
  if (!count) return '';
  return count === 1 ? t('common.costs.itemCurrentPriceExcludedCostDoes') : t('common.costs.itemsCurrentPriceExcludedCostDo', { count });
}
