import { categoryId, categoryLabel } from '../itemLabels.js';
// Categorical colors by catalog category: fixed by entity, never by
// position. The palette was validated on the dark background (#11161f) with the dataviz validator.
export const CATEGORY_COLORS = {
  Currency: '#3987e5',
  Fragments: '#d95926',
  Breach: '#199e70',
  Runes: '#c98500',
  Ritual: '#d55181',
  Uniques: '#9b6cf0',
};
const OTHER = 'Other';

export function distribution(items) {
  const groups = new Map();
  for (const item of items) {
    const category = categoryId(item.category);
    const key = Object.hasOwn(CATEGORY_COLORS, category) ? category : OTHER;
    groups.set(key, (groups.get(key) || 0) + item.total);
  }
  const total = [...groups.values()].reduce((a, b) => a + b, 0);
  const order = [...Object.keys(CATEGORY_COLORS), OTHER];
  return order
    .filter((name) => groups.get(name) > 0)
    .map((id) => ({
      id,
      name: categoryLabel(id),
      value: groups.get(id),
      share: total > 0 ? groups.get(id) / total : 0,
      color: CATEGORY_COLORS[id] || '#6b7280',
    }));
}
