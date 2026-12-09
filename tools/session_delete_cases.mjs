// Session deletion in the real SessionsPanel.vue: no click in the same burst confirms a count that just appeared.
// Imported by tools/capture_dialog_test.mjs.
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { createClickGuard } from '../overlay/src/dashboard/clickGuard.js';
import { component, focus, freeClock, holdClock, mount, settle, text, time, vue } from './click_dom.mjs';

let Panel;
before(async () => {
  Panel = await component('dashboard/SessionsPanel.vue');
  holdClock();
});
after(freeClock);

const session = (id) => ({ id, name: `S${id}`, maps: 2, started_at: '2026-11-01T10:00:00+00:00', ended_at: null, leagues: [], profit_divine: 1 });

// List with three sessions (3 is active) and session 1's dialog open with marker m1, already read. The parent behaves as sessions.js does.
async function screen(onKeydown) {
  const state = vue.reactive({ preview: null, sessions: [1, 2, 3].map(session) });
  const [sent, asked] = [[], []];
  const view = mount(
    () => vue.h(
      'div',
      { onKeydown },
      vue.h(Panel, {
        sessions: state.sessions,
        active: 3,
        forgetPreview: state.preview,
        onSession: (cmd, extra) => asked.push([cmd, extra.id]),
        onDeleteSession: ({ id, name, maps }) => (state.preview = { id, name, maps, captures: null, crops: null }),
        onConfirmDelete: () => (sent.push(state.preview.mark), (state.preview = null)),
        onCancelDelete: () => (state.preview = null),
      }),
    ),
    vue,
    'group',
  );
  const show = async (mark, ms = 10, id = 1) => {
    time.now += ms;
    state.preview = { id, name: `S${id}`, maps: 3, captures: 1, crops: 1, protected: false, mark };
    await settle();
  };
  time.now += 10000;
  await view.click(view.button('Excluir')[0]);
  await show('m1');
  time.now += 2000;
  return { ...view, state, sent, asked, show };
}

test('Esc na confirmação cancela a exclusão, devolve o foco e não chega às Configurações', async (t) => {
  let settingsEsc = 0;
  const view = await screen(() => settingsEsc++);
  t.after(view.unmount);
  const event = {
    key: 'Escape',
    defaultPrevented: false,
    cancelBubble: false,
    preventDefault() {
      this.defaultPrevented = true;
    },
    stopPropagation() {
      this.cancelBubble = true;
    },
  };
  assert.equal(focus(), view.cancel());
  for (let el = focus(); el && !event.cancelBubble; el = el.parent) el.props.onKeydown?.(event);
  await settle();
  assert.equal(view.dialog(), undefined);
  assert.equal(settingsEsc, 0);
  assert.equal(event.defaultPrevented, true);
  assert.equal(focus(), view.button('Excluir')[0]);
  assert.deepEqual(view.sent, []);
});

for (const reply of [10, 120, 300, 440, 460, 480, 700, 1000]) {
  test(`rajada de 1 a 8 cliques, prévia de volta em ${reply} ms: só a primeira confirmação sai, e depois de ler a nova vale`, async () => {
    for (let clicks = 1; clicks <= 8; clicks += 1) {
      for (const gap of [33, 120, 230, 320, 440]) {
        const view = await screen();
        const start = time.now;
        let shown = false;
        const until = async (at) => {
          if (!shown && start + reply <= at) {
            time.now = start + reply;
            shown = true;
            await view.show('m2', 0);
          }
          time.now = at;
        };
        for (let n = 0; n < clicks; n += 1) {
          await until(start + n * gap);
          await view.click(view.dialog() && view.yes());
        }
        const burst = `${clicks} cliques a cada ${gap} ms`;
        assert.deepEqual(view.sent, ['m1'], burst);
        await until(Math.max(time.now, start + reply));
        await view.click(view.yes(), 460);
        assert.deepEqual(view.sent, ['m1', 'm2'], burst);
        view.unmount();
      }
    }
  });
}

test('clique normal: lê e confirma de primeira', async () => {
  const view = await screen();
  await view.click(view.yes());
  assert.deepEqual(view.sent, ['m1']);
  view.unmount();
});

test('as contagens que chegam com o diálogo aberto travam de novo: o botão acabou de ganhar o número', async () => {
  const view = await screen();
  await view.click(view.cancel());
  await view.click(view.button('Excluir')[0], 1000);
  await view.show('m3', 800);
  await view.click(view.yes(), 100);
  assert.deepEqual(view.sent, []);
  await view.click(view.yes(), 460);
  assert.deepEqual(view.sent, ['m3']);
  view.unmount();
});

test('Cancelar nunca trava e devolve o foco; as outras linhas respondem com a prévia recém-aberta', async () => {
  const view = await screen();
  await view.click(view.yes());
  await view.show('m2', 480);
  await view.click(view.yes(), 1);
  await view.click(view.button('Continuar')[1], 1);
  assert.deepEqual(view.asked, [['session_activate', 2]]);
  await view.click(view.cancel(), 1);
  assert.ok(!view.dialog());
  assert.equal(text(focus()).trim(), 'Excluir');
  assert.deepEqual(view.sent, ['m1']);
  view.unmount();
});

test('relógio do sistema que volta uma hora não prende a trava', () => {
  const realNow = Date.now;
  try {
    const guard = createClickGuard();
    guard.hold();
    Date.now = () => realNow() - 3600 * 1000;
    assert.equal(guard.blocked(), true);
    time.now += 460;
    assert.equal(guard.blocked(), false);
  } finally {
    Date.now = realNow;
  }
});
