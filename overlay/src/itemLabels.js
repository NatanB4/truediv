import { t } from './i18n/index.js';
import ptBR from './i18n/pt-BR/dashboard.js';

const categoryKeys = {
  Currency: 'dashboard.categories.Currency',
  Fragments: 'dashboard.categories.Fragments',
  Runes: 'dashboard.categories.Runes',
  Essences: 'dashboard.categories.Essences',
  Breach: 'dashboard.categories.Breach',
  Ritual: 'dashboard.categories.Ritual',
  Abyss: 'dashboard.categories.Abyss',
  Delirium: 'dashboard.categories.Delirium',
  Expedition: 'dashboard.categories.Expedition',
  SoulCores: 'dashboard.categories.SoulCores',
  Idols: 'dashboard.categories.Idols',
  Verisium: 'dashboard.categories.Verisium',
  LineageSupportGems: 'dashboard.categories.LineageSupportGems',
  UncutGems: 'dashboard.categories.UncutGems',
  UniqueWeapons: 'dashboard.categories.UniqueWeapons',
  UniqueArmours: 'dashboard.categories.UniqueArmours',
  UniqueAccessories: 'dashboard.categories.UniqueAccessories',
  UniqueFlasks: 'dashboard.categories.UniqueFlasks',
  UniqueCharms: 'dashboard.categories.UniqueCharms',
  UniqueJewels: 'dashboard.categories.UniqueJewels',
  UniqueSanctumRelics: 'dashboard.categories.UniqueSanctumRelics',
  UniqueTablets: 'dashboard.categories.UniqueTablets',
  PrecursorTablets: 'dashboard.categories.PrecursorTablets',
  Uniques: 'dashboard.categories.Uniques',
  Tablets: 'dashboard.categories.Tablets',
  Waystones: 'dashboard.categories.Waystones',
  OtherMoney: 'dashboard.categories.OtherMoney',
  Other: 'dashboard.categories.other',
};

// Categorias que versões anteriores do motor enviavam com o rótulo em português.
const legacyCategories = new Map([
  ['Únicos', 'Uniques'],
  ['Tábuas', 'Tablets'],
  ['Outros', 'Other'],
  ['Outros monetários', 'OtherMoney'],
]);

export const UNIDENTIFIED_UNIQUE = 'unique_unidentified';
const uniqueNameKey = 'dashboard.items.unconfirmedUnique';
export const itemLabel = ({ id, name }) => (id === UNIDENTIFIED_UNIQUE || (id == null && name === ptBR[uniqueNameKey]) ? t(uniqueNameKey) : name);
export const categoryId = (category) => legacyCategories.get(category) ?? category;

export function categoryLabel(category, fallback = category) {
  const id = categoryId(category);
  return Object.hasOwn(categoryKeys, id) ? t(categoryKeys[id]) : fallback;
}
