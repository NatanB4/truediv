import { categoryId } from './itemLabels.js';
import { t } from './i18n/index.js';
// Custo de entrada (N2): de onde veio o preço de cada linha, usos dos tablets e as cotações
// do cache que um tablet ou waystone da estratégia pode usar no lugar do preço digitado.

// Categorias do catálogo ampliado (truediv/unique_money.py) aceitas como cotação do cache.
export const CACHE_CATEGORIES = ['Tablets', 'Waystones'];
const CACHE_PREFIXES = ['tablet:', 'waystone:'];

// Tetos do motor (truediv/costs.py, C2 do QA): os campos do editor usam como `max`, e o rascunho não mostra
// Infinity nem um custo que o motor recusaria.
export const COST_LIMITS = { price: { div: 100000, ex: 100000000 }, quantity: 10000, uses: 1000 };
const LINE_CAP = 100000 * 1000 * 10000; // div por unidade × quantidade, os maiores que uma linha aceita

// Custo de uma linha do rascunho, ou null quando a conta estoura (não finita, negativa ou fora do teto).
export function lineTotal(unit, quantity) {
  const value = unit * quantity;
  return Number.isFinite(value) && value >= 0 && value <= LINE_CAP ? value : null;
}

// Componente com número fora do formato ou do teto: a estratégia gravada antes do teto (o motor marca
// `invalid` e mantém o valor finito) ou um valor digitado agora. Fica sem cotação até ser corrigido.
export function componentNeedsFix(component) {
  const within = (value, cap, min = 0) => typeof value === 'number' && Number.isFinite(value) && value >= min && value <= cap;
  if (!within(component.quantity, COST_LIMITS.quantity)) return true;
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

// Fonte do preço de uma linha congelada no mapa; null em custos gravados antes da fonte.
export function sourceText(line) {
  return SOURCES[line?.source] || null;
}

// "uso 3 de 10" numa linha de tablet do mapa; null fora de tablet ou sem contagem.
export function useText(line) {
  if (!line?.uses || !line.use) return null;
  return t('common.costs.tabletUse', { used: line.use, total: line.uses });
}

// Mesma chave do motor (truediv/costs.py: tablet_key) para o comando "tablet_new".
export function tabletKey(profileId, component) {
  return `${profileId}:${component.item_id || component.label}`;
}

// Usos que o tablet vale: a parte inteira, como no motor (truediv/costs.py: whole_uses). Estratégia antiga pode
// ter decimal gravado; o contador sempre contou em ciclos inteiros.
const wholeUses = (component) => Math.max(1, Math.floor(Number(component.uses) || 1));

// Usos que o tablet atual ainda tem, no perfil vindo do motor (uses_spent por tablet).
export function usesLeft(component) {
  const total = wholeUses(component);
  const spent = Math.min(total, Math.max(0, Number(component.uses_spent) || 0));
  return total - spent;
}

// Itens do catálogo ampliado que servem de cotação para tablets e waystones.
export function cacheCatalog(items) {
  return (items || []).filter((item) => CACHE_CATEGORIES.includes(categoryId(item.category)) && CACHE_PREFIXES.some((p) => item.id?.startsWith(p)));
}

// Preço em div de um componente manual/tablet: a cotação do cache quando existe, senão o digitado.
// Preço em exalted sem a taxa Ex/Div da liga não vira o mesmo número em divine: fica 0 e
// `componentUnpriced` avisa.
export function componentPrice(component, cached, exaltedPerDivine) {
  const quote = component.item_id ? cached?.get(component.item_id)?.value_divine : null;
  const rate = component.unit === 'ex' ? exaltedPerDivine : 1;
  const price = quote > 0 ? quote : rate > 0 ? (Number(component.price) || 0) / rate : 0;
  const perUse = component.kind === 'tablet' ? price / wholeUses(component) : price;
  return { perUse, fromCache: quote > 0 };
}

// Componente da estratégia sem preço agora (W7): item do catálogo sem cotação, ou preço em exalted sem
// a taxa Ex/Div da liga (cotações ainda não carregadas). Fica fora do custo, como no motor
// (truediv/costs.py: price_profile); não é o mesmo que custar 0. `catalog`: Map id → item do catálogo.
export function componentUnpriced(component, catalog, cached, exaltedPerDivine) {
  if (componentNeedsFix(component)) return true;
  if (component.kind === 'catalog') return Boolean(component.item_id) && !(catalog?.get(component.item_id)?.value_divine > 0);
  if (component.item_id && cached?.get(component.item_id)?.value_divine > 0) return false;
  return component.unit === 'ex' && !(exaltedPerDivine > 0);
}

// "2 itens sem cotação agora: fora do custo (não custam 0)"; '' sem nenhum.
export function costUnpricedText(count) {
  if (!count) return '';
  return count === 1 ? t('common.costs.itemCurrentPriceExcludedCostDoes') : t('common.costs.itemsCurrentPriceExcludedCostDo', { count });
}
