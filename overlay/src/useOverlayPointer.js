// Mouse do overlay. Com o clique atravessando, a barra do topo e os botões continuam recebendo o mouse; o
// resto da janela deixa o clique ir para o jogo. Quem liga e desliga o mouse é o processo principal, pela posição do cursor
// (overlay-pointer.cjs: ele vê a barra de arrastar); a página manda a altura da barra e se o cursor está num botão do corpo.
import { ref } from 'vue';

// Até 3 px embaixo da barra são a borda do desenho e o arredondamento da janela, não conteúdo.
const SLACK_PX = 3;
// O que a página manda ao processo principal. No mínimo, o que existir embaixo da barra (aviso, revelação, fala do Breu,
// sobra da altura mínima da janela) deixa o clique ir para o jogo, com "clique atravessa" ligado ou não: decide a altura
// da janela, não uma lista de conteúdos. `barHeight` com `on` desligado: a faixa embaixo da barra mínima; 0 = não há.
export function pointerConfig({ passthrough, settingsOpen, minimal, barBottom, windowBottom }) {
  const below = Boolean(minimal && windowBottom - barBottom > SLACK_PX);
  const on = !settingsOpen && Boolean(passthrough || below);
  return { on, barHeight: on || minimal ? barBottom : 0, wholeBar: false };
}
// O cursor sobre um controle (botão, campo ou o balão inteiro do Breu) segura o clique. No mínimo, em mapa, nada embaixo da
// barra segura, nem o balão; os botões ao lado da barra (`onBar`) seguram inteiros, mesmo mais altos que ela.
export function holdsClick({ minimal, inMap, barBottom }, y, control, onBar = false) {
  return Boolean(control && (onBar || !(minimal && inMap && y >= barBottom)));
}

// `read`: () => os campos de pointerConfig e de holdsClick, lidos na hora.
export function useOverlayPointer(api, read) {
  const hovered = ref(false);
  let sent = null;
  let on = false;
  let interactive = false;
  let point = null; // último ponto em que a página viu o mouse

  // O que está sob o mouse segura o clique?
  function look() {
    const control = document.elementFromPoint(point.x, point.y)?.closest('button, input, select, [data-interactive="true"]');
    const next = holdsClick(read(), point.y, control, Boolean(control?.closest('[data-bar]')));
    if (next === interactive) return;
    interactive = next;
    api.setInteractive(next);
  }
  function send() {
    const state = read();
    const config = pointerConfig(state);
    const key = JSON.stringify([config, Boolean(state.inMap)]); // entrar em mapa solta o botão que o cursor segurava
    if (key === sent) {
      // O botão sumiu debaixo do mouse parado: solta. Só solta, nunca segura: na barra de arrastar a página não vê o mouse, e o
      // último ponto pode ser velho.
      if (interactive) look();
      return;
    }
    sent = key;
    on = config.on;
    interactive = false; // o processo principal também zera ao receber a configuração
    api.setPointer(config);
  }
  function onMouseMove(event) {
    hovered.value = true;
    point = { x: event.clientX, y: event.clientY };
    if (on) look();
  }
  // O processo principal viu o cursor sair: os dois lados esquecem o botão (só num deles, o da volta não seria mandado).
  function leave() {
    hovered.value = false;
    interactive = false;
  }
  return { hovered, send, onMouseMove, leave };
}
