import assert from 'node:assert/strict';
import { test } from 'node:test';
import { useUnreadableRuns } from '../overlay/src/dashboard/unreadableRuns.js';
import { useMapDrops } from '../overlay/src/dashboard/mapDrops.js';
import commands from '../overlay/electron/engine-commands.cjs';
import { component, mount, settle, text, vue } from './click_dom.mjs';

const map = { key: 'map-a', area: 'Pit', started_at: '2026-11-26T12:00:00-03:00', reason: 'loot_mismatch', can_repair: true };

test('a lista de Drops conserva os filtros da resposta, inclusive ao atualizar', () => {
  const sent = [];
  const api = { command: (cmd, fields) => sent.push(commands.checkCommand('dashboard', cmd, structuredClone(fields)).message) };
  const drops = useMapDrops(api);
  const view = useUnreadableRuns(api);
  const scope = { session: 3, range: 'week', league: 'unknown' };
  drops.request(scope.session, scope.range, { league: scope.league });
  drops.onMessage({ type: 'map_drops', ...scope, maps: [], outside: { unreadable: 1 } });
  view.open(drops.unreadableScope?.value);
  assert.deepEqual(sent.at(-1), { cmd: 'unreadable_runs', ...scope });

  const answer = { type: 'unreadable_runs', ...scope, runs: [map] };
  assert.equal(view.onMessage({ ...answer, league: 'Runes of Aldur' }), false);
  assert.equal(view.runs.value, null);
  assert.equal(view.onMessage(answer), true);
  assert.equal(view.runs.value.length, drops.unreadable.value);
  view.refresh();
  assert.deepEqual(sent.at(-1), { cmd: 'unreadable_runs', ...scope });
  view.close();

  view.open({ session: 3, range: 'all' });
  assert.deepEqual(sent.at(-1), { cmd: 'unreadable_runs', session: 3, range: 'all' });
  view.close();
});
const setup = () => {
  const sent = [];
  const view = useUnreadableRuns({
    command: (cmd, extra) => sent.push({ cmd, ...extra }),
  });
  view.open({ session: 3, range: 'week' });
  view.onMessage({
    type: 'unreadable_runs',
    session: 3,
    range: 'week',
    runs: [map],
  });
  return { view, sent };
};

test('a lista separa os motivos e a confirmação renderizada segue a resposta do motor', async (t) => {
  const UnreadableRuns = await component('dashboard/UnreadableRuns.vue');
  const { view, sent } = setup();
  view.runs.value.push({ key: 'map-b', area: 'Ice Cave', started_at: null, reason: 'invalid_price', can_repair: false });
  view.runs.value.push({ key: 'map-c', area: null, started_at: null, reason: 'incomplete_record', can_repair: false });
  globalThis.document = { activeElement: null };
  globalThis.window = { addEventListener() {}, removeEventListener() {} };
  const dom = mount(() => vue.h(UnreadableRuns, { view }));
  t.after(() => {
    dom.unmount();
    delete globalThis.document;
    delete globalThis.window;
  });
  const panel = () => text(dom.find((el) => el.props.role === 'dialog'));
  assert.match(panel(), /Pit.*\d{2}\/\d{2}\/\d{4}.*total gravado é diferente/);
  assert.match(panel(), /Ice Cave.*Data e hora ilegíveis.*preço ou uma quantidade inválida.*soma dos itens não corrige/);
  assert.match(panel(), /Área desconhecida.*Registro incompleto/);
  assert.equal(dom.button('Usar a soma dos itens').length, 1);
  assert.equal(dom.button('Excluir o mapa').length, 3);
  await dom.click(dom.button('Excluir o mapa')[1]);
  assert.equal(dom.button('Confirmar exclusão').length, 0);
  view.onMessage({ type: 'unreadable_preview', key: 'map-b', maps: 1 });
  await settle();
  assert.match(panel(), /Excluir 1 mapa\? Não dá para desfazer\./);
  await dom.click(dom.button('Confirmar exclusão')[0]);
  assert.equal(dom.button('Excluindo…')[0].disabled, true);
  assert.deepEqual(sent.at(-1), { cmd: 'unreadable_delete', key: 'map-b', confirm: true, maps: 1 });
  view.onMessage({ type: 'unreadable_delete', key: 'map-b', maps: 1 });
  await settle();
  assert.match(panel(), /Mapa excluído/);
  assert.doesNotMatch(panel(), /Ice Cave/);
});

test('a exclusão usa a contagem do motor, confirma o mapa e trava cliques até a resposta', () => {
  const { view, sent } = setup();
  view.preview(map);
  view.remove();
  assert.deepEqual(sent.at(-1), { cmd: 'unreadable_preview', key: map.key });
  view.onMessage({ type: 'unreadable_preview', key: map.key, maps: 1 });
  view.remove();
  view.remove();
  view.repair(map);
  assert.deepEqual(sent.slice(2), [{ cmd: 'unreadable_delete', key: map.key, confirm: true, maps: 1 }]);
  assert.equal(view.busy.value, 'unreadable_delete');
  view.onMessage({
    type: 'error',
    cmd: 'history',
    message: 'Erro de outro pedido',
  });
  assert.equal(view.busy.value, 'unreadable_delete');
  view.onMessage({
    type: 'error',
    undelivered: 'unreadable_delete',
    message: 'erro interno',
  });
  assert.equal(view.busy.value, null);
  assert.doesNotMatch(view.feedback.value, /erro interno/);
});

test('só a dashboard pode enviar alterações e o IPC encaminha a confirmação', () => {
  const extra = { key: map.key, maps: 1, confirm: true, unexpected: 'x' };
  assert.equal(commands.checkCommand('overlay', 'unreadable_delete', extra).ok, false);
  assert.deepEqual(commands.checkCommand('dashboard', 'unreadable_delete', extra).message, {
    cmd: 'unreadable_delete',
    key: map.key,
    maps: 1,
    confirm: true,
  });
});

test('a validação do motor aparece como veio e uma falha inesperada fica genérica', () => {
  const { view } = setup();
  view.repair(map);
  const expected = 'Esse mapa já saiu da lista de ilegíveis.';
  view.onMessage({ type: 'error', cmd: 'unreadable_repair', message: expected });
  assert.equal(view.feedback.value, expected);
  assert.equal(view.busy.value, null);

  const next = setup().view;
  next.repair(map);
  next.onMessage({ type: 'error', cmd: 'unreadable_repair', message: 'sqlite3: detalhe interno' });
  assert.doesNotMatch(next.feedback.value, /sqlite3|detalhe interno/);
});

test('só o mapa acionado mostra Corrigindo… e o prazo libera a tela com uma mensagem', async (t) => {
  const UnreadableRuns = await component('dashboard/UnreadableRuns.vue');
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const { view, sent } = setup();
  view.runs.value.push({ ...map, key: 'map-b' });
  globalThis.document = { activeElement: null };
  globalThis.window = { addEventListener() {}, removeEventListener() {} };
  const dom = mount(() => vue.h(UnreadableRuns, { view }));
  t.after(() => {
    dom.unmount();
    delete globalThis.document;
    delete globalThis.window;
  });

  const repair = dom.button('Usar a soma dos itens')[0];
  await dom.click(repair);
  assert.equal(dom.button('Corrigindo…').length, 1);
  assert.equal(dom.button('Corrigindo…')[0].disabled, true);
  assert.equal(dom.button('Usar a soma dos itens')[0].disabled, true);
  view.repair(map);
  assert.equal(sent.filter(({ cmd }) => cmd === 'unreadable_repair').length, 1);

  t.mock.timers.tick(12000);
  await settle();
  assert.equal(view.busy.value, null);
  assert.match(view.feedback.value, /ainda não confirmou o resultado/);
  assert.equal(dom.button('Atualizar lista')[0].disabled, false);
});
