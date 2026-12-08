import assert from 'node:assert/strict';
import { before, test } from 'node:test';
import { useMapDrops } from '../overlay/src/dashboard/mapDrops.js';
import { searchSettings } from '../overlay/src/dashboard/settings/settingsIndex.js';
import { useEngineReplies } from '../overlay/src/dashboard/useEngineReplies.js';
import { useDashboardEngineEvents } from '../overlay/src/dashboard/useDashboardEngineEvents.js';
import { useLootUndo } from '../overlay/src/dashboard/useLootUndo.js';
import { setLanguage } from '../overlay/src/i18n/index.js';
import { component, mount, settle, text, vue } from './click_dom.mjs';
import { renderer } from './render_kit.mjs';

let draw;
before(async () => {
  draw = await renderer({
    LeagueDialog: 'dashboard/LeagueDialog.vue',
    MapDrops: 'dashboard/MapDrops.vue',
    MapsView: 'dashboard/MapsView.vue',
    OverlayHeader: 'components/OverlayHeader.vue',
    PriceStatus: 'dashboard/PriceStatus.vue',
    PriceUpdateNotice: 'components/PriceUpdateNotice.vue',
    SessionPrompt: 'dashboard/SessionPrompt.vue',
    SessionsPanel: 'dashboard/SessionsPanel.vue',
    StatsView: 'dashboard/StatsView.vue',
    VisualSection: 'dashboard/settings/VisualSection.vue',
  });
});

for (const [view, props] of [
  ['SessionsPanel', (session) => ({ sessions: [session], active: session.id })],
  ['SessionPrompt', (session) => ({ prompt: session, engine: {} })],
]) {
  test(`${view} assinala o lucro quando há um mapa ilegível fora da soma`, async () => {
    const session = { id: 1, name: 'Farm de teste', maps: 12, profit_divine: 3.2, unreadable: 1 };
    const result = await draw(view, props(session));
    assert.match(result.text, /12 mapas/);
    assert.match(result.text, view === 'SessionPrompt' ? /\+3,20 \? , incompleto div/ : /\+3,20 div \?/);
    assert.match(result.text, /1 mapa ilegível fora da soma/);
  });

  for (const [state, profit, amount] of [
    ['volta lida e firme', 3.2, /\+3,20 div/],
    ['volta pendente', -0.125, /−0,13 div/],
  ]) {
    test(`${view} mantém o lucro sem marca com ${state} e todos os mapas legíveis`, async () => {
      const session = { id: 1, name: 'Farm de teste', maps: 1, profit_divine: profit, unreadable: 0, profit_level: 'firm' };
      const result = await draw(view, props(session));
      assert.match(result.text, amount);
      assert.doesNotMatch(result.text, /div \?|~|fora da soma/);
    });
  }
}

const FIRST = 'Liga QA 1';
const SECOND = 'Liga QA 2';
const available = [{ id: FIRST }, { id: SECOND }];
const submitButton = (html) => html.match(/<button\b[^>]*type="submit"[^>]*>/)?.[0] || '';
const disabled = /\sdisabled(?=[\s=>])/;

test('Mapas mantém as últimas cifras e a marca de confiança durante a falha de atualização', async () => {
  const priceAt = new Date(2026, 10, 30, 14, 32).toISOString();
  const props = {
    range: 'session',
    sessionActive: true,
    history: {
      totals: {
        value: {
          loot: 5,
          gross: 6,
          cost: 1,
          perHour: 20,
          rateSeconds: 900,
          rateLevel: 'approx',
        },
      },
      cumulative: { value: [] },
      confidence: { value: null },
      runs: { value: [] },
      historyTotal: { value: 0 },
      selected: { value: null },
      selectedRun: { value: null },
      loading: { value: false },
      waiting: { value: false },
    },
  };
  const show = async (prices, live = {}) =>
    (
      await draw('MapsView', {
        ...props,
        live: {
          prices,
          price_source: 'ninja',
          inventory_value: 2,
          location: 'map',
          ...live,
        },
      })
    ).text;
  const failed = await show({
    ninja_at: priceAt,
    updates: { ninja: 'failed' },
  });
  assert.match(failed, /Cotações de 30\/11 14:32 · atualização indisponível/);
  assert.match(failed, /\+5,00 div/);
  assert.match(failed, /~\+20,0 div\/h/);
  assert.match(failed, /Inventário 2,00 div/);
  assert.match(
    await show({
      ninja_at: priceAt,
      updates: { ninja: 'failed' },
      refreshing: true,
    }),
    /tentando atualizar…/,
  );
  assert.match(await show({ ninja_at: priceAt, updates: { ninja: 'pending' } }), /entram ao sair do mapa/);
  assert.match(await show({ updates: { ninja: 'failed' } }), /Sem cotações salvas · atualização indisponível/);
  assert.match(await show({ updates: { ninja: null }, refreshing: true }), /Buscando cotações…/);
  assert.match(
    await show({ enabled: true, updates: { ninja: null } }, { league: { id: null, list: 'unavailable' } }),
    /Sem cotações salvas · lista de ligas indisponível/,
  );
  assert.match(
    await show({ ninja_at: priceAt, updates: { ninja: 'failed', community: null } }, { price_source: 'community' }),
    /poe\.ninja · Cotações de 30\/11 14:32 · atualização indisponível/,
  );
  assert.match(await show({ updates: { ninja: 'disabled' } }), /Sem cotações salvas · atualização desligada/);
  assert.doesNotMatch(await show(null), /Cotações de|Sem cotações salvas/);
  assert.doesNotMatch(await show({ ninja_at: priceAt, updates: { ninja: null } }), /Cotações de|Sem cotações salvas/);
});

test('Cotações durante uma falha mostram a data mais antiga entre as categorias em uso', async () => {
  const latest = new Date(2026, 10, 30, 14, 32).toISOString();
  const oldest = new Date(2026, 10, 27, 8, 15).toISOString();
  const prices = { ninja_at: latest, categories: [{ fetched_at: latest }, { fetched_at: oldest }], updates: { ninja: 'failed' } };
  const { text } = await draw('PriceUpdateNotice', { live: { prices } });
  assert.match(text, /Cotações desde 27\/11 08:15 · atualização indisponível/);
});

test('o primeiro download automático mostra que está buscando cotações', async () => {
  const { text } = await draw('PriceUpdateNotice', { live: { prices: { updates: { ninja: 'loading' } } } });
  assert.match(text, /Buscando cotações…/);
});

test('a successful baseline reset removes only the matching Undo toast', async (t) => {
  let receive;
  let queue;
  const api = { onEngine: (callback) => (receive = callback), command() {} };
  const ignore = { onMessage() {} };
  const view = mount(() =>
    vue.h({
      setup() {
        queue = useLootUndo({ api });
        useDashboardEngineEvents(api).connect({
          engine: ignore,
          locks: ignore,
          unreadable: ignore,
          drops: ignore,
          replies: ignore,
          priceReliability: ignore,
          sessions: { ...ignore, refresh() {}, requestStats() {} },
          history: { load() {} },
          requestDrops() {},
          pushNotice: queue.push,
          clearBaseUndo: queue.clearBaseUndo,
        });
        return () => null;
      },
    }),
  );
  t.after(view.unmount);
  const entry = { started_at: '2026-11-30T17:00:00Z', seed: 7, entry: 2 };
  receive({ type: 'notice', code: 'engine.quality.base_set', undo: { cmd: 'run_base_reset', ...entry } });
  receive({ type: 'notice', code: 'engine.quality.base_reset', base_reset: { ...entry, entry: 1 } });
  assert.equal(queue.notice.value.undo.entry, 2);
  receive({ type: 'notice', code: 'engine.quality.base_reset', base_reset: entry });
  assert.equal(queue.notice.value, null);
});

test('the baseline picker distinguishes an unknown inventory value from an empty inventory', async (t) => {
  const BasePicker = await component('dashboard/BasePicker.vue');
  const read = { at: '2026-11-30T17:00:00Z', source: 'passiva', top: [] };
  const candidates = [
    { ...read, read_id: 1, value_divine: null },
    { ...read, read_id: 2, value_divine: 0 },
  ];
  const view = mount(() => vue.h(BasePicker, { entries: [{ entry: 1, kind: 'none', candidates }] }));
  t.after(view.unmount);
  await view.click(view.button('Escolher a base')[0]);
  const [unknown, zero] = view.find(({ tag }) => tag === 'ul').kids.filter(({ tag }) => tag === 'li');
  assert.match(text(unknown), /Valor desconhecido/);
  assert.match(text(zero), /0,00/);
});

test('o cabeçalho do overlay usa o texto de partida quando ainda não recebeu um status', async () => {
  const { text } = await draw('OverlayHeader', {});
  assert.match(text, /Preparando o motor…/);
});

test('Configurações deixa de mostrar a falha manual quando a próxima atualização é aplicada', async (t) => {
  let replies;
  const view = mount(() =>
    vue.h({
      setup() {
        replies = useEngineReplies({});
        return () => null;
      },
    }),
  );
  t.after(view.unmount);
  replies.onMessage({ type: 'price_refresh', status: 'failed', message: 'Não foi possível atualizar. Sem cotações salvas.', feeds: { ninja: 'failed' } });
  const show = async (ninja) => {
    const prices = { enabled: true, updates: { ninja } };
    replies.onMessage({ type: 'state', prices });
    return (await draw('PriceStatus', { result: replies.priceResult.value, prices })).text;
  };
  assert.match(await show('failed'), /Não foi possível atualizar\. Sem cotações salvas\./);
  assert.doesNotMatch(await show(null), /Não foi possível atualizar\./);
  assert.doesNotMatch(await show('failed'), /Não foi possível atualizar\./);
});

test('Confirmar sem seleção ou sem liga elegível fica desabilitado e explica o que falta', async () => {
  const unselected = await draw('LeagueDialog', {
    league: { id: null, confirmed: false, available },
  });
  assert.match(submitButton(unselected.html), disabled);
  assert.match(unselected.text, /Escolha uma liga da lista para confirmar\./);

  const unavailable = await draw('LeagueDialog', {
    league: { id: FIRST, confirmed: false, available: [] },
  });
  assert.match(submitButton(unavailable.html), disabled);
  assert.match(unavailable.text, /Sem a lista de ligas do servidor/);

  const selected = await draw('LeagueDialog', {
    league: { id: FIRST, confirmed: false, available },
  });
  assert.ok(submitButton(selected.html));
  assert.doesNotMatch(submitButton(selected.html), disabled);
  assert.match(selected.text, /Confirmar Liga QA 1/);
});

test('escolher ou trocar de liga só avisa sobre o fechamento quando existe mapa aberto', async (t) => {
  const LeagueDialog = await component('dashboard/LeagueDialog.vue');
  const state = vue.reactive({
    mapOpen: false,
    league: { id: null, confirmed: false, available },
  });
  const choices = [];
  globalThis.document = { activeElement: null };
  t.after(() => delete globalThis.document);
  const view = mount(() =>
    vue.h(LeagueDialog, {
      ...state,
      onChoose: (choice) => choices.push(choice),
    }),
  );
  t.after(view.unmount);
  const option = view.find(({ tag, props }) => tag === 'input' && props.value === SECOND);
  option.props['onUpdate:modelValue'](SECOND);
  await settle();
  const warning = () => text(view.find(({ props }) => props.role === 'status'));
  const submit = () => view.find(({ props }) => props.type === 'submit');
  assert.equal(submit().disabled, false);
  assert.equal(text(submit()), 'Confirmar Liga QA 2');
  assert.match(warning(), /Ao confirmar Liga QA 2/);
  assert.match(warning(), /próxima leitura completa do inventário no Refúgio vira a base/);
  assert.match(warning(), /cotações dessa liga quando estiverem disponíveis/);
  assert.doesNotMatch(warning(), /mapa aberto/);

  state.mapOpen = true;
  await settle();
  assert.match(warning(), /O mapa aberto pode ser fechado\./);
  state.league.id = FIRST;
  await settle();
  assert.equal(text(submit()), 'Trocar para Liga QA 2');
  assert.match(warning(), /O mapa aberto será fechado\./);
  state.mapOpen = false;
  await settle();
  assert.doesNotMatch(warning(), /mapa aberto/);
  view.find(({ tag }) => tag === 'form').props.onSubmit({ preventDefault() {} });
  assert.deepEqual(choices, [{ league: SECOND }]);
});

for (const [locale, switching, firstChoice, closed] of [
  ['pt-BR', /dessa liga\. O mapa aberto será fechado\. Os mapas/, /disponíveis\. O mapa aberto pode ser fechado\. Os mapas/, /disponíveis\. Os mapas/],
  ['en', /that league\. The open map will be closed\. Completed maps/, /available\. The open map may be closed\. Completed maps/, /available\. Completed maps/],
  [
    'ja',
    /使います。開いているマップは終了します。完了したマップ/,
    /使います。開いているマップが終了する場合があります。完了したマップ/,
    /使います。完了したマップ/,
  ],
]) {
  test(`league warnings join sentences correctly in ${locale}`, async (t) => {
    setLanguage(locale);
    t.after(() => setLanguage('pt-BR'));
    const LeagueDialog = await component('dashboard/LeagueDialog.vue');
    const state = vue.reactive({ mapOpen: true, league: { id: FIRST, confirmed: true, available } });
    globalThis.document = { activeElement: null };
    t.after(() => delete globalThis.document);
    const view = mount(() => vue.h(LeagueDialog, { ...state }));
    t.after(view.unmount);
    view.find(({ tag, props }) => tag === 'input' && props.value === SECOND).props['onUpdate:modelValue'](SECOND);
    await settle();
    const warning = () => text(view.find(({ props }) => props.role === 'status'));
    assert.match(warning(), switching);
    state.league = { ...state.league, id: null, confirmed: false };
    await settle();
    assert.match(warning(), firstChoice);
    state.mapOpen = false;
    await settle();
    assert.match(warning(), closed);
  });
}

test('Statistics explains why the open third map is outside the measured maps', async () => {
  const period = { overall: { runs: 2 }, time: { runs: 2, runs_measured: 2, total: 189, seconds: { map: 189 } } };
  const open = await draw('StatsView', { period: { ...period, open_maps: 1 } });
  const closed = await draw('StatsView', { period });
  assert.match(open.text, /2 mapas/);
  assert.match(open.text, /1 mapa de fora: em andamento/);
  assert.doesNotMatch(closed.text, /em andamento/);
});

test('Previous session marks partial profit even when every map is readable', async () => {
  const prompt = { id: 1, name: 'Farm de Pit', maps: 7, profit_divine: 10.5, unreadable: 0, profit_level: 'unknown' };
  const { text } = await draw('SessionPrompt', { prompt, engine: {} });
  assert.match(text, /\+10,5 \? , incompleto div/);
});

test('Previous session marks partial profit alongside the unreadable-map count', async () => {
  const prompt = { id: 1, name: 'Farm de Pit', maps: 7, profit_divine: 10.5, unreadable: 1, profit_level: 'unknown' };
  const { text } = await draw('SessionPrompt', { prompt, engine: {} });
  assert.match(text, /\+10,5 \? , incompleto div/);
  assert.match(text, /1 mapa ilegível fora da soma/);
});

test('Previous session announces incomplete profit even with zero unreadable maps', async () => {
  const prompt = { id: 1, name: 'Farm de Pit', maps: 7, profit_divine: 10.5, unreadable: 0, profit_level: 'unknown' };
  for (const [language, announcement] of [
    ['en', ', incomplete'],
    ['pt-BR', ', incompleto'],
    ['ja', '、不完全'],
  ]) {
    const { html } = await draw('SessionPrompt', { prompt, engine: {} }, language);
    const dialogText = html.match(/<p id="[^"]+" class="text-slate-300">([\s\S]*?)<\/p>/)?.[1];
    assert.ok(dialogText?.includes(`<span class="sr-only">${announcement}</span>`), dialogText);
  }
});

test('a demonstração do overlay é identificada na tela e na busca', async () => {
  const label = 'Prévia do overlay com dados de exemplo';
  const preview = await draw('VisualSection', {
    modelValue: {
      theme: 'original',
      opacity: 0.92,
      motion: 'reduced',
      fontScale: 1,
    },
  });
  assert.ok(preview.text.includes(label) && preview.text.includes('Sandspit'));
  assert.doesNotMatch(preview.text, /Prévia ao vivo/);
  assert.equal(searchSettings('prévia').find(({ id }) => id === 'visual-preview')?.label, label);
});

test('cinco mapas divididos entre estratégias não cumprem a amostra mínima de uma estratégia', async () => {
  const { text } = await draw('StatsView', {
    period: {
      overall: { runs: 5 },
      strategies: [
        { name: 'QA 1', runs: 3 },
        { name: 'QA 2', runs: 2 },
      ],
    },
  });
  assert.match(text, /Melhor estratégia Exige 5 mapas na mesma estratégia e Div\/h calculável neste período\./);
});

test('cinco mapas da mesma área em grupos de nível e estratégia diferentes não bastam para o melhor mapa', async () => {
  const { text } = await draw('StatsView', {
    period: {
      overall: { runs: 5 },
      by_map: [
        { area: 'mapa-qa', area_level: 15, profile_id: 1, runs: 2 },
        { area: 'mapa-qa', area_level: 15, profile_id: 2, runs: 2 },
        { area: 'mapa-qa', area_level: 16, profile_id: 1, runs: 1 },
      ],
    },
  });
  assert.match(text, /Melhor mapa Exige 5 mapas do mesmo tipo, nível e estratégia, com Div\/h calculável neste período\./);
});

const item = (name, value, share, unpriced = 0, quantity = 3) => ({
  id: name,
  name,
  appearances: 3,
  frequency: 1,
  avg_quantity: quantity / 3,
  value_per_map: value,
  share,
  unpriced,
  quantity,
});

const map = (items, loot, unpriced = 0, others = {}) => ({
  area: 'MapPit',
  area_name: 'Pit',
  runs: 3,
  loot_per_map: loot,
  items,
  others: { value_per_map: 0, share: 0, quantity: 0, unpriced: 0, ...others },
  quantity: items.reduce((total, row) => total + row.quantity, others.quantity ?? 0),
  unpriced,
  unpriced_runs: unpriced ? 3 : 0,
});

async function screen(entry) {
  const drops = useMapDrops({ command() {} });
  drops.request('all', 'all');
  drops.onMessage({
    type: 'map_drops',
    session: 'all',
    range: 'all',
    maps: [entry],
  });
  return (
    await draw('MapDrops', {
      maps: drops.maps.value,
      outside: drops.outside.value,
    })
  ).text;
}

test('a linha toda sem cotação mostra ? e fica sem fatia', async () => {
  const text = await screen(map([item('Chaos Orb', 1, 1), item('Junk Rune', 0, 0, 3)], 1, 3));
  assert.match(text, /Junk Rune 100% 3\/3 ×1,0 \? Loot por mapa/);
});

test('a média e as fatias dos três mapas parciais dizem qual parte entrou', async () => {
  const text = await screen(map([item('Chaos Orb', 1, 1), item('Junk Rune', 0, 0, 3)], 1, 3));
  assert.match(text, /Pit 3 mapas ~1,00 div\/mapa/);
  assert.match(text, /loot médio ~1,00 div por mapa/);
  assert.match(text, /Fatias sobre o valor cotado \(3 de 6 unidades\)\./);
  assert.match(text, /Chaos Orb 100% 3\/3 ×1,0 1,00 100%/);
  assert.match(text, /Loot por mapa ~1,00 100%/);
});

test('sem nenhuma cotação, a média é ? e as fatias ficam ocultas com o motivo', async () => {
  const text = await screen(map([item('Junk Rune', 0, 0, 3)], 0, 3));
  assert.match(text, /Pit 3 mapas \? div\/mapa/);
  assert.match(text, /loot médio \? div por mapa/);
  assert.match(text, /Sem fatias porque nenhuma unidade tem cotação\./);
  assert.match(text, /Loot por mapa \?$/);
  assert.doesNotMatch(text, /Fatia do loot|0,00|100%.*100%/);
});

test('Outros itens faz parte da cobertura e uma cotação explícita de zero continua valendo zero', async () => {
  const text = await screen(
    map([item('Chaos Orb', 1, 1), item('Scrap', 0, 0)], 1, 2, {
      quantity: 2,
      unpriced: 2,
    }),
  );
  assert.match(text, /Fatias sobre o valor cotado \(6 de 8 unidades\)\./);
  assert.match(text, /Scrap 100% 3\/3 ×1,0 0,00 0%/);
  assert.match(text, /Outros itens \(menos de 3 aparições\) \? Loot por mapa ~1,00 100%/);
});

test('uma linha com cotação em parte das unidades mostra o valor cotado com ~', async () => {
  const text = await screen(map([item('Chaos Orb', 1, 1, 3, 6)], 1, 3));
  assert.match(text, /Chaos Orb 100% 3\/3 ×2,0 ~1,00 100%/);
});

test('quando parte das unidades tem cotação zero, a média e o aviso mostram a cobertura', async () => {
  const text = await screen(map([item('Scrap', 0, 0), item('Junk Rune', 0, 0, 3)], 0, 3));
  assert.match(text, /loot médio ~0,00 div por mapa/);
  assert.match(text, /Sem fatias porque o valor cotado é zero \(3 de 6 unidades\)\./);
  assert.doesNotMatch(text, /Fatia do loot/);
});

test('todos os drops cotados mantêm os valores e as fatias sem aviso', async () => {
  const text = await screen(map([item('Chaos Orb', 1, 0.25), item('Quoted Rune', 3, 0.75)], 4));
  assert.match(text, /loot médio 4,00 div por mapa/);
  assert.match(text, /Quoted Rune 100% 3\/3 ×1,0 3,00 75%/);
  assert.match(text, /Chaos Orb 100% 3\/3 ×1,0 1,00 25%/);
  assert.match(text, /Loot por mapa 4,00 100%/);
  assert.doesNotMatch(text, /Fatias sobre|Sem fatias|[~?]/);
});

test('carregando e sem mapas não exibem aviso de cotação', async () => {
  const props = { maps: null };
  const loading = await draw('MapDrops', props);
  const empty = await draw('MapDrops', { maps: [] });
  assert.match(loading.text, /Carregando…/);
  assert.match(empty.text, /Nenhum mapa entrou nesta tabela no período\./);
  for (const { text } of [loading, empty]) assert.doesNotMatch(text, /Fatias sobre|Sem fatias|loot médio/);
});

test('mapa fechado sem drops mostra média zero e explica por que não há fatias', async () => {
  const text = await screen(map([], 0));
  assert.match(text, /Pit 3 mapas 0,00 div\/mapa/);
  assert.match(text, /loot médio 0,00 div por mapa/);
  assert.match(text, /Sem fatias porque nenhum drop foi registrado\./);
  assert.doesNotMatch(text, /Fatia do loot|100%/);
});
