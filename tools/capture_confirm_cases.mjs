// The capture deletion dialog in the real DataSection.vue (compiled in a fake DOM): no click from the same double
// or triple click confirms a count that just appeared. Imported by tools/capture_dialog_test.mjs.
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { component, focus, freeClock, holdClock, mount, settle, text, time, vue } from './click_dom.mjs';
import { useEngineReplies } from '../overlay/src/dashboard/useEngineReplies.js';
import { setLanguage, t } from '../overlay/src/i18n/index.js';

let Section;
let sent = [];
before(async () => {
  globalThis.window ??= {};
  globalThis.window.truediv = { command: (cmd, extra) => sent.push({ cmd, ...extra }) };
  Section = await component('dashboard/DataSection.vue');
  holdClock();
});
after(freeClock);

const USAGE = { retention_days: 7, protected: false, choices: [0, 7, 14, 30], captures: 4, capture_sets: 4, capture_bytes: 9, crops: 0, crop_bytes: 0 };
const ACTIONS = {
  clear: { cmd: 'captures_clear', confirm: true },
  retention: { cmd: 'data_retention_set', days: 7, confirm: true },
  unprotect: { cmd: 'capture_protect_set', on: false, confirm: true },
};

// The screen with the action dialog open (count `n`, marker `m<n>`) and already read.
async function screen(action, captures = 4) {
  const info = vue.reactive({ usage: USAGE, preview: null, bundle: null, captures: null });
  const screen = mount(() => vue.h(Section, { info }), vue, 'group');
  const view = {
    ...screen,
    info,
    trigger: () => screen.button('Apagar capturas agora')[0],
    async preview(n, ms = 10) {
      time.now += ms;
      info.captures = {
        type: 'capture_preview',
        action,
        days: 7,
        protected: false,
        captures: n,
        files: n,
        runs: 1,
        sessions: 1,
        oldest: null,
        newest: null,
        mark: `m${n}`,
      };
      await settle();
    },
  };
  time.now += 10000;
  await view.click(view.trigger());
  await view.preview(captures);
  sent = [];
  time.now += 2000;
  return view;
}
const marks = () => sent.map((one) => one.mark);

test('open Data & Diagnostics updates preview usage after publication and after pending deletion finishes', async (context) => {
  context.after(() => setLanguage('pt-BR'));
  for (const locale of ['pt-BR', 'en', 'ja']) {
    setLanguage(locale);
    sent = [];
    let receive;
    const view = mount(() => vue.h({
      setup() {
        const { dataInfo, onMessage } = useEngineReplies(window.truediv);
        receive = onMessage;
        return () => vue.h(Section, { info: dataInfo });
      },
    }));
    try {
      const usage = { ...USAGE, type: 'data_usage', captures: 0, capture_sets: 0, previews: 0, preview_bytes: 0 };
      const trigger = () => view.button(t('dashboard.dataSection.deleteCapturesNow'))[0];
      const publish = (revision, pending) => receive({ type: 'state', reading_records_revision: revision, reading_previews_pending: pending });
      publish(0, 1);
      receive(usage);
      await settle();
      assert.ok(trigger().disabled, locale);
      sent = [];
      publish(1, 1);
      await settle();
      assert.deepEqual(sent, [{ cmd: 'data_usage' }], locale);
      receive({ ...usage, previews: 1, preview_bytes: 1024 });
      await settle();
      assert.ok(!trigger().disabled, locale);
      assert.ok(view.find((node) => node.tag === 'p' && text(node) === t('dashboard.dataSection.previewUsage', {
        previews: t('dashboard.dataSection.previewCount', { count: 1 }), size: '1 KB',
      })), locale);
      sent = [];
      publish(1, 0);
      await settle();
      assert.deepEqual(sent, [{ cmd: 'data_usage' }], locale);
      receive(usage);
      await settle();
      assert.ok(trigger().disabled, locale);
    } finally {
      view.unmount();
    }
  }
});

for (const [action, command] of Object.entries(ACTIONS)) {
  test(`${action}: o 2º clique do duplo clique não confirma a prévia que reabriu, e depois de ler ela vale`, async () => {
    const view = await screen(action);
    await view.click(view.yes());
    assert.deepEqual(sent, [{ ...command, mark: 'm4' }]);
    await view.preview(5);
    assert.ok(text(view.dialog()).includes(action === 'unprotect' ? '5 capturas' : 'Apagar 5 capturas'));
    assert.ok(focus() === view.cancel(), 'o foco volta ao caminho seguro');
    await view.click(view.yes(), 200);
    assert.deepEqual(marks(), ['m4']);
    await view.click(view.yes(), 1000);
    assert.deepEqual(marks(), ['m4', 'm5']);
    assert.ok(!view.dialog());
  });
}

test('prévia que demora mais que a trava do clique: a trava conta de quando ela aparece', async () => {
  const view = await screen('clear');
  await view.click(view.yes());
  await view.preview(5, 480);
  await view.click(view.yes(), 20);
  assert.deepEqual(marks(), ['m4']);
});

test('troca direta de uma prévia por outra, sem fechar, trava de novo e o foco vai para Cancelar', async () => {
  const view = await screen('clear');
  const yes = view.yes();
  yes.focus();
  await view.preview(6);
  assert.ok(view.yes() === yes, 'é o mesmo botão na tela, agora com outro número');
  await view.click(yes, 100);
  assert.deepEqual(sent, []);
  assert.ok(focus() === view.cancel());
});

test('triplo clique (e tecla segurada no botão): só uma pausa de leitura confirma o número novo', async () => {
  const view = await screen('clear');
  await view.click(view.yes());
  await view.preview(5);
  for (const gap of [240, 240, 240, 33, 33, 400]) await view.click(view.yes(), gap);
  assert.deepEqual(marks(), ['m4']);
  await view.click(view.yes(), 460);
  assert.deepEqual(marks(), ['m4', 'm5']);
});

test('Cancelar nunca trava: fecha na hora em que o diálogo abre ou reabre e devolve o foco a quem abriu', async () => {
  const view = await screen('clear');
  await view.click(view.yes());
  assert.ok(focus() === view.trigger());
  await view.preview(5);
  await view.click(view.cancel(), 1);
  assert.ok(!view.dialog());
  assert.ok(focus() === view.trigger());
  assert.deepEqual(marks(), ['m4']);
});

test('depois de apagar: a linha diz quantas e recebe o foco se o botão que abriu ficou desabilitado', async () => {
  const view = await screen('clear');
  await view.click(view.yes());
  view.info.usage = { ...USAGE, captures: 0, capture_sets: 0, removed: 4, removed_files: 4 };
  await settle();
  assert.equal(text(focus()), '4 capturas apagadas.');
});
