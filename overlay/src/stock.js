// Estoque para N mapas (state.map_stock, truediv/map_stock.py): quantos mapas a estratégia
// ativa ainda paga com a última leitura completa do inventário. Sem leitura completa e
// fresca não há número: o texto pede a leitura em vez de mostrar estoque velho.

const plural = (n, one, many) => (n === 1 ? one : many);

// Um item pelo nome; com mais de um, o primeiro e "mais N" (o detalhe da dashboard lista todos).
function names(list) {
  if (list.length <= 1) return list.join('');
  return `${list[0]} e mais ${list.length - 1}`;
}

// { text, short, tone, detail } para o overlay, ou null sem estratégia com item de catálogo.
// tone: 'good' (sobra), 'warn' (só mais 1 mapa), 'bad' (falta item), 'quiet' (sem número).
export function stockView(stock) {
  if (!stock || !Array.isArray(stock.items) || !stock.items.length) return null;
  const unchecked = stock.unchecked?.length ? `Não conferido (fora do catálogo): ${stock.unchecked.join(', ')}.` : '';
  const detail = [`Estratégia ${stock.profile || 'ativa'}. Conta só o inventário, não o baú.`, unchecked].filter(Boolean).join(' ');
  if (stock.maps == null) {
    return { text: 'Estoque: abra o inventário no Hideout para contar', short: 'Estoque: sem leitura', tone: 'quiet', detail };
  }
  const short = names(stock.short || []);
  if (stock.maps === 0) {
    return { text: `Sem estoque para outro mapa · falta ${short}`, short: `Falta ${short}`, tone: 'bad', detail };
  }
  const maps = `Dá para ${stock.maps} ${plural(stock.maps, 'mapa', 'mapas')}`;
  return {
    text: `${maps} · depois falta ${short}`,
    short: maps,
    tone: stock.maps === 1 ? 'warn' : 'good',
    detail,
  };
}

// Linhas da dashboard: uma por item da estratégia, com o que tem e quantos mapas isso paga.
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
