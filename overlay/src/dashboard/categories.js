import { t } from '../i18n/index.js';
// Cores categóricas por categoria do catálogo: fixas por entidade, nunca por
// posição. Paleta validada no fundo escuro (#11161f) com o validador do dataviz.
export const CATEGORY_COLORS = {
  Currency: '#3987e5',
  Fragments: '#d95926',
  Breach: '#199e70',
  Runes: '#c98500',
  Ritual: '#d55181',
  Únicos: '#9b6cf0',
};
export const OTHER = {
  get name() {
    return t('dashboard.categories.other');
  },
  color: '#6b7280',
};

export function distribution(items) {
  const groups = new Map();
  for (const item of items) {
    const key = CATEGORY_COLORS[item.category] ? item.category : OTHER.name;
    groups.set(key, (groups.get(key) || 0) + item.total);
  }
  const total = [...groups.values()].reduce((a, b) => a + b, 0);
  const order = [...Object.keys(CATEGORY_COLORS), OTHER.name];
  return order
    .filter((name) => groups.get(name) > 0)
    .map((name) => ({
      name,
      value: groups.get(name),
      share: total > 0 ? groups.get(name) / total : 0,
      color: CATEGORY_COLORS[name] || OTHER.color,
    }));
}
