import assert from 'node:assert/strict';
import { test } from 'node:test';
import { text } from './click_dom.mjs';
import { open } from './mascot_lifecycle_kit.mjs';
import en from '../overlay/src/i18n/en/mascot.js';

test('instalação nova abre com o Breu no guia; concluir remove a animação e o balão', async (t) => {
  const view = await open(t);
  await view.state(21);
  assert.ok(view.line(/Oi, eu sou o Breu/));
  assert.ok(view.mascot());
  assert.ok(view.line(/automaticamente.*primeira sessão/));
  for (let i = 1; i < 12; i += 1) await view.click(view.button('Próximo')[0]);
  await view.click(view.button('Concluir')[0]);
  assert.equal(Boolean(view.mascot()), false);
  assert.equal(Boolean(view.line(/Oi, eu sou o Breu/)), false);
});

test('desligar durante o guia deixa as instruções e tira o Breu; trocar de sessão encerra o guia', async (t) => {
  const view = await open(t, {
    defaultsVersion: 2,
    guide: 'new',
    mascotMode: 'guide',
    mascotSound: true,
  });
  await view.state(31);
  await view.click(view.choice('Nunca'));
  assert.equal(Boolean(view.mascot()), false);
  assert.ok(view.button('Próximo').length);
  await view.click(view.button('Próximo')[0]);
  assert.ok(view.line(/pode pular quando quiser/i));
  await view.state(32);
  assert.equal(view.button('Próximo').length, 0);
  assert.equal(view.settings.value.guide, 'done');
  await view.click(view.choice('Sempre'));
  assert.ok(view.mascot());
});

test('overlay conserva os avisos de inventário e a dica de loot com o Breu desligado', async (t) => {
  const view = await open(t, {
    defaultsVersion: 2,
    guide: 'done',
    mascotMode: 'off',
    freeCellsLimit: 3,
    lootTipDismissed: false,
    mascotMuted: {},
  });
  await view.state(41, { free_cells: 4, free_cells_at: 'leitura-1' });
  assert.equal(Boolean(view.line(/Inventário quase cheio/)), false);
  assert.ok(view.line(/Abra o inventário no Refúgio e espere/));
  await view.state(41, { free_cells: 3, free_cells_at: 'leitura-2' });
  assert.ok(view.line(/Inventário quase cheio/));
  await view.state(41, { free_cells: 3, location: 'map' });
  assert.equal(Boolean(view.line(/Inventário quase cheio/)), false);
  const run = { active: true, entries: 2, started_at: '2026-12-03T16:00:00Z' };
  await view.state(41, { current: run, runs: [run] });
  assert.ok(view.line(/2 entradas no mesmo mapa/));
});

test('se a reabertura começa outra sessão, encerra o guia pausado da primeira', async (t) => {
  const view = await open(t, {
    defaultsVersion: 2,
    guide: 'paused',
    guideStep: 2,
    guideSessionId: 51,
    mascotMode: 'guide',
  });
  await view.state(52);
  assert.equal(view.settings.value.guide, 'done');
  assert.equal(Boolean(view.mascot()), false);
});

test('as configurações das duas janelas descrevem os avisos e concordam nos cinco estados do Breu', async (t) => {
  const view = await open(t, null, { settingsOnly: true });
  const options = [
    ['guide', 'Só no guia'],
    ['on', 'Sempre'],
    ['off', 'Nunca'],
  ];
  for (const [mascotMode, guide, shown, help] of [
    ['guide', 'new', true, 'O Breu aparece automaticamente no guia da primeira sessão e some ao fim do guia ou da sessão.'],
    ['guide', 'running', true, 'O Breu aparece automaticamente no guia da primeira sessão e some ao fim do guia ou da sessão.'],
    ['guide', 'done', false, 'O guia da primeira sessão terminou. Para ver o Breu, escolha Sempre.'],
    ['on', 'done', true, 'O Breu aparece nesta sessão e nas próximas.'],
    ['off', 'running', false, 'O Breu não aparece, nem no guia da primeira sessão.'],
  ]) {
    Object.assign(view.settings.value, { mascotMode, guide });
    await view.nextTick();
    for (const [mode, label] of options) {
      const controls = view.choices(label);
      assert.equal(controls.length, 2, `${label} nas duas configurações`);
      for (const button of controls) {
        assert.equal(button.props['aria-pressed'], mode === mascotMode, `${mascotMode}/${guide}`);
        const description = view.find((el) => el.props.id === button.parent.props['aria-describedby']);
        assert.equal(text(description), `${help} Com o Breu escondido, os avisos aparecem em texto.`);
      }
    }
    assert.equal(Boolean(view.mascot()), shown);
  }
});

for (const [window, control] of [
  ['dashboard', 0],
  ['overlay', 1],
]) {
  test(`um clique em Sempre na ${window} durante o guia mantém o Breu depois`, async (t) => {
    const view = await open(t, undefined, { dashboardControls: true });
    await view.state(55);
    assert.equal(view.settings.value.mascotMode, 'guide');
    for (let line = 1; line < 12; line += 1) await view.click(view.choice('Próximo'));
    const options = view.choices('Sempre');
    assert.equal(options.length, 2);
    await view.click(options[control]);
    assert.equal(view.settings.value.mascotMode, 'on');
    await view.click(view.choice('Concluir'));
    assert.equal(view.settings.value.guide, 'done');
    assert.ok(view.pet());
    await view.state(56);
    assert.ok(view.pet());
  });
}

const TEXT_GUIDE = [
  'Este guia mostra como acompanhar seu loot.',
  'Você pode pular quando quiser.',
  'No Refúgio, o TrueDiv lê seu inventário. Essa é a base.',
  'Loot é só o que entrar depois dela, durante o mapa.',
  'Sessão é um período de jogo que começa do zero.',
  'Estratégia é quanto custa entrar no mapa.',
  'O overlay fica sobre o jogo, pequeno e quieto.',
  'Use este botão para mostrar ou ocultar o overlay.',
  'Lucro é loot menos custo. O selo vê os itens da estratégia.',
  'Âmbar: só parte deles sumiu do inventário. Confira o custo.',
  'Você pode escolher se quer ver o Breu nas próximas sessões.',
  'A escolha fica em Configurações › Mascote (Breu).',
];
for (const [state, settings] of [
  ['desligado', { mascotMode: 'off' }],
  ['silenciado', { mascotMode: 'guide', mascotSilencedSession: 57 }],
]) {
  test(`guia em texto percorre os seis passos com o Breu ${state}`, async (t) => {
    const view = await open(t, { defaultsVersion: 2, ...settings });
    await view.state(57);
    for (const [i, expected] of TEXT_GUIDE.entries()) {
      assert.equal(view.guideText(), expected);
      assert.equal(Boolean(view.mascot()), false);
      await view.click(view.choice(i === TEXT_GUIDE.length - 1 ? 'Concluir' : 'Próximo'));
    }
    assert.equal(view.settings.value.guide, 'done');
  });
}

test('sem dashboard na primeira sessão, a troca esconde o Breu e preserva o guia em texto', async (t) => {
  const view = await open(t, undefined, { dashboard: false });
  await view.state(58);
  assert.equal(view.settings.value.guideSessionId, null);
  await view.state(59, { free_cells: 3, free_cells_at: 'leitura-2' });
  assert.equal(Boolean(view.bubble()), false);
  assert.ok(view.notice('Inventário quase cheio. Esvazie'));
  await view.state(58, { free_cells: 3, free_cells_at: 'leitura-3' });
  assert.equal(Boolean(view.bubble()), false, 'voltar à sessão anterior não traz o Breu de volta');
  await view.openDashboard();
  await view.state(59);
  assert.equal(view.guideText(), TEXT_GUIDE[0]);
  assert.equal(Boolean(view.mascot()), false);
  assert.equal(view.settings.value.mascotMode, 'guide');
  assert.ok(view.line(/A primeira sessão terminou e o guia fica em texto\. Para ver o Breu, escolha Sempre\./));
});

for (const [choice, label, id] of [
  ['new', 'Começar nova sessão', 62],
  ['continue', 'Continuar', 61],
]) {
  test(`v1.0.0: escolher ${label} na abertura inicia o guia na sessão confirmada`, async (t) => {
    const view = await open(t, { defaultsVersion: 1, showMascot: true, guide: 'new' });
    await view.state(61, { session_prompt: { id: 61, name: 'Sessão anterior', maps: 2, profit_divine: 0 } });
    assert.equal(view.button('Próximo').length, 0);
    const guideSessionWhileAsking = view.settings.value.guideSessionId;
    await view.click(view.choice(label), 500);
    assert.equal(
      view.commands.some(([cmd, data]) => cmd === 'session_open_choice' && data.choice === choice),
      true,
    );
    await view.state(id);
    assert.ok(view.line(/Oi, eu sou o Breu/));
    assert.equal(view.settings.value.guideSessionId, id);
    assert.equal(guideSessionWhileAsking, null, 'a pergunta não vincula o guia à sessão anterior');
  });
}

test('o guia aguarda começar de fato, inclusive quando já há uma sessão no mapa', async (t) => {
  const view = await open(t);
  await view.state(71, { location: 'map' });
  assert.equal(view.settings.value.guideSessionId, null);
  await view.state(71);
  assert.ok(view.line(/Oi, eu sou o Breu/));
  assert.equal(view.settings.value.guideSessionId, 71);
});

test('migração do guia concluído mantém o Breu escondido, inclusive ao retomar a sessão', async (t) => {
  const view = await open(t, { defaultsVersion: 1, showMascot: true, guide: 'done' });
  await view.state(81);
  assert.equal(Boolean(view.mascot()), false);
  assert.equal(view.choice('Só no guia').props['aria-pressed'], true);
});

test('migração de showMascot false mantém o guia em texto, inclusive ao escolher Nova', async (t) => {
  const view = await open(t, { defaultsVersion: 1, showMascot: false, guide: 'paused', guideStep: 1 });
  await view.state(91, { session_prompt: { id: 91, name: 'Sessão anterior', maps: 2, profit_divine: 0 } });
  await view.click(view.choice('Começar nova sessão'), 500);
  await view.state(92);
  assert.ok(view.line(/TrueDiv lê seu inventário/));
  assert.equal(Boolean(view.mascot()), false);
  await view.click(view.button('Pular guia')[0]);
  await view.state(92);
  assert.equal(view.button('Próximo').length, 0);
  assert.equal(view.settings.value.guide, 'done');
});

test('a mesma sessão retoma o passo salvo, com o Breu só após o motor confirmar o ID', async (t) => {
  const view = await open(t, { defaultsVersion: 2, mascotMode: 'guide', guide: 'paused', guideStep: 2, guideSessionId: 101 });
  await view.state(null, { free_cells: 3, free_cells_at: 'leitura-sem-sessao' });
  assert.equal(Boolean(view.bubble()), false);
  assert.equal(view.choice('Só no guia').props['aria-pressed'], true);
  await view.state(101);
  assert.ok(view.line(/Sessão é um período/));
  assert.ok(view.mascot());
});

test('o último passo explica quando o Breu sai e onde religá-lo', async (t) => {
  const view = await open(t, { defaultsVersion: 2, mascotMode: 'guide', guide: 'paused', guideStep: 5 });
  await view.state(111);
  assert.ok(view.line(/^Depois do guia, só fico se você quiser\.$/));
  await view.click(view.button('Próximo')[0]);
  assert.ok(view.line(/^A escolha fica em Configurações › Mascote \(Breu\)\.$/));
});

test('espaço e base aparecem em texto durante o intervalo após a fala de sessão nova', async (t) => {
  const view = await open(t, { defaultsVersion: 2, mascotMode: 'on', guide: 'done', freeCellsLimit: 3 });
  await view.state(121);
  view.settings.value.language = 'en';
  await view.nextTick();
  await view.state(122);
  const lines = [en['mascot.speech.new-session.1'], en['mascot.speech.new-session.2'], en['mascot.speech.new-session.3']];
  assert.ok(view.find((el) => el.tag === '#t' && lines.some((line) => text(el).trim() === line)));
  view.settings.value.language = 'pt-BR';
  await view.nextTick();
  const reading = new Date().toISOString();
  await view.state(122, { free_cells: 3, free_cells_at: reading, baseline_read_at: reading, capture: { phase: 'base', at: reading } });
  assert.ok(view.notice('Inventário quase cheio. Esvazie'));
  assert.ok(view.notice('Inventário lido no Refúgio às'));
});

test('Breu ligado fala da base sem duplicar o aviso; silêncio corta o áudio real e a base continua em texto', async (t) => {
  const view = await open(t, { defaultsVersion: 2, mascotMode: 'on', guide: 'done', mascotSound: true });
  const reading = '2026-12-03T16:00:00Z';
  await view.state(131);
  await view.state(131, { baseline_read_at: reading, capture: { phase: 'base', at: reading } });
  const audio = view.audio.filter((sound) => !sound.paused);
  assert.equal(audio.length, 1, 'o toque da base realmente tocou');
  assert.ok(view.bubble());
  assert.equal(Boolean(view.notice('Inventário lido no Refúgio às')), false);
  assert.equal(Boolean(view.line(/Abra o inventário no Refúgio e espere/)), false);
  await view.click(view.bubble());
  assert.equal(audio[0].paused, true);
  assert.equal(Boolean(view.bubble()), false);
  assert.ok(view.notice('Inventário lido no Refúgio às'));
  assert.equal(Boolean(view.pet()), false, 'o silêncio também esconde o Breu da dashboard');
  await view.state(132);
  assert.ok(view.pet(), 'o Breu volta na sessão seguinte');
});
