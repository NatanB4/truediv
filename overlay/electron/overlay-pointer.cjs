// Mouse sobre o overlay, decidido pelo processo principal pela posição do cursor.
// A barra de arrastar não gera mousemove na página (nem repassado com "clique atravessa")
// e ainda dispara mouseleave, então a página não sabe sozinha onde o cursor está.
// O estado de ignorar o mouse fica só aqui: a página manda a configuração e se o
// cursor está sobre um botão do corpo; quem chama setIgnoreMouseEvents é este módulo.
const { screen } = require('electron');

const IDLE_MS = 120;
// Com uma parte da janela que atravessa, a ronda é pela distância: apertada só com o cursor dentro ou perto (a decisão sai
// antes do clique, sem gancho do mouse), folgada longe, e a de sempre quando não há nada a decidir.
const FAR_MS = 33;
const NEAR_MS = 8;
const NEAR_PX = 150;

// Distância do ponto (na tela) até a janela, por eixo; 0 = dentro.
const distance = (point, b) => Math.max(b.x - point.x, point.x - (b.x + b.width - 1), b.y - point.y, point.y - (b.y + b.height - 1), 0);

function createOverlayPointer(getWindow) {
  let config = { on: false, barHeight: 0, wholeBar: false };
  let interactive = false; // cursor sobre botão/input do corpo, visto pelo mousemove da página
  let ignoring = false;
  let forwarding = false; // o repasse do mouse é um gancho global do Windows: só com o cursor dentro da janela
  let hover = false;
  let onBar = false;
  let cursor = null; // posição relativa à janela, ou null fora dela
  let landing = false; // cursor fora, e no ritmo dele a próxima leitura já é na barra
  let last = null; // leitura anterior (posição na tela e o prazo até esta), para saber o ritmo
  let timer = null; // null = a ronda ainda não começou
  let hidden = false; // overlay escondido (opacidade 0): o mouse sempre atravessa
  let previousWindow = null;

  function window() {
    const win = getWindow();
    if (!win || win.isDestroyed()) return null;
    if (win !== previousWindow) {
      previousWindow = win;
      ignoring = forwarding = hover = onBar = interactive = landing = false;
      cursor = last = null;
    }
    return win;
  }

  function setIgnore(win, next, forward = false) {
    if (next === ignoring && forward === forwarding) return;
    ignoring = next;
    forwarding = forward;
    win.setIgnoreMouseEvents(next, forward ? { forward: true } : undefined);
  }

  function apply(win) {
    const bar = Boolean(cursor) && (config.wholeBar || cursor.y < config.barHeight);
    if (config.on && bar !== onBar) {
      onBar = bar;
      win.webContents.send('overlay-bar', bar);
    } else if (!config.on && onBar) {
      onBar = false;
      win.webContents.send('overlay-bar', false);
    }
    if (hidden) setIgnore(win, true);
    // "Atravessa" desligado e nada embaixo da barra: a janela recebe o mouse, menos na sobra de até 3 px embaixo da barra
    // mínima (barHeight 0 = a janela inteira, estendido e compacto). De longe não ignora nada: clique rápido não se perde.
    else if (!config.on) setIgnore(win, Boolean(cursor && config.barHeight && cursor.y >= config.barHeight));
    else if (cursor) setIgnore(win, !(bar || interactive), !(bar || interactive));
    // Fora da janela o repouso é ignorar: nada embaixo da barra engole o clique. A caminho da barra, já recebe.
    else setIgnore(win, !landing);
  }

  // Lê o cursor, decide e marca a próxima leitura. Configuração nova e mostrar/esconder leem na hora: a posição guardada pode
  // ter até o prazo da ronda de idade.
  function tick() {
    clearTimeout(timer);
    const win = window();
    let wait = IDLE_MS;
    if (win) {
      const shown = win.isVisible() && !hidden; // escondido, o cursor conta como fora: a página não vê o mouse
      const at = screen.getCursorScreenPoint();
      const b = win.getBounds();
      const inside = shown && distance(at, b) === 0;
      const step = { x: last ? at.x - last.x : 0, y: last ? at.y - last.y : 0 };
      const near = distance(at, b) <= NEAR_PX;
      if (shown && (config.on || config.barHeight)) wait = near ? NEAR_MS : config.on ? FAR_MS : IDLE_MS;
      const pace = last ? Math.min(1, wait / last.wait) : 0;
      const next = { x: at.x + step.x * pace, y: at.y + step.y * pace };
      cursor = inside ? { x: at.x - b.x, y: at.y - b.y } : null;
      if (!inside) interactive = false; // o botão ficou para trás: na volta, a página diz de novo (ela também zera, ao saber da saída)
      landing = distance(next, { ...b, height: config.barHeight }) === 0;
      last = { ...at, wait };
      if (inside !== hover) {
        hover = inside;
        win.webContents.send('overlay-hover', inside);
      }
      apply(win);
    }
    timer = setTimeout(tick, wait);
  }

  return {
    start: tick,
    // { on, barHeight (px), wholeBar }: a página manda ao montar, ao trocar de modo e de escala.
    configure(next) {
      config = {
        on: Boolean(next?.on),
        barHeight: Number.isFinite(next?.barHeight) ? Math.max(0, Math.min(200, next.barHeight)) : 0,
        wholeBar: Boolean(next?.wholeBar),
      };
      interactive = false; // a página zera junto ao mandar a configuração
      if (timer) tick();
    },
    // Overlay oculto ou minimizado pelo sistema.
    setHidden(value) {
      hidden = Boolean(value);
      if (timer) return tick();
      const win = window();
      if (win) apply(win);
    },
    setInteractive(value) {
      interactive = Boolean(value);
      // Pedido do mousemove que chegou atrasado, com o cursor já fora: a página é avisada de novo da saída. Sem isso ela acharia
      // que segura, aqui já estaria esquecido, e na volta ao botão o clique iria para o jogo.
      if (timer) tick();
      if (value && !cursor) window()?.webContents.send('overlay-hover', false);
      const win = window();
      if (win) apply(win);
    },
  };
}

module.exports = { createOverlayPointer };
