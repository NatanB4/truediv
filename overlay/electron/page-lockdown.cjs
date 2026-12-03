// O que as páginas não podem fazer: permissões do navegador, downloads, sair do app e buscar qualquer coisa que não seja um
// arquivo local. A página só fala com o processo principal pelo preload, e nada abre no navegador (não há openExternal).
// Vale para toda página que o app criar, e além da CSP do index.html.
const path = require('node:path');
const { fileURLToPath, pathToFileURL } = require('node:url');

// Esquemas internos: imagem embutida no CSS e as DevTools do desenvolvimento.
const INTERNAL = ['data:', 'devtools:'];

// O arquivo da URL está dentro de uma destas pastas?
function inside(url, folders) {
  try {
    const file = path.resolve(fileURLToPath(url)).toLowerCase();
    return folders.some((folder) => file.startsWith(`${path.resolve(folder).toLowerCase()}${path.sep}`));
  } catch {
    return false;
  }
}

// Só arquivo de disco local. `file://servidor/pasta` (e `file:////servidor`) é um compartilhamento de rede: abrir um ícone
// de lá entregaria a credencial do Windows do jogador ao servidor. Fora do disco, só o próprio app (`root`) e a pasta de
// dados dele (`folders`): o AppData redirecionado para a rede, comum em empresa, é onde ficam os ícones.
function allowedUrl(url, root, platform = process.platform, folders = []) {
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    return false;
  }
  if (INTERNAL.includes(parsed.protocol)) return true;
  if (parsed.protocol !== 'file:') return false;
  if (parsed.href.startsWith(root)) return true; // os arquivos do próprio app
  if (inside(parsed.href, folders)) return true;
  if (parsed.host) return false;
  return platform === 'win32' ? /^\/[A-Za-z]:\//.test(parsed.pathname) : !parsed.pathname.startsWith('//');
}

// `page`: caminho do index.html. `folders`: pastas de dados do app.
function lockDown({ app, session, page, folders = [], refused = () => {} }) {
  const root = `${pathToFileURL(path.dirname(page)).href}/`;
  const known = session.defaultSession;
  known.setPermissionRequestHandler((_contents, permission, answer) => {
    refused(`Permissão recusada à página: ${permission}.`);
    answer(false);
  });
  known.setPermissionCheckHandler(() => false);
  known.setDevicePermissionHandler(() => false);
  known.on('will-download', (event) => event.preventDefault());
  known.webRequest.onBeforeRequest((details, answer) => {
    const cancel = !allowedUrl(details.url, root, process.platform, folders);
    if (cancel) refused(`Acesso recusado à página: ${details.resourceType} fora do app.`);
    answer({ cancel });
  });
  app.on('web-contents-created', (_event, contents) => {
    contents.setWindowOpenHandler(() => ({ action: 'deny' }));
    for (const name of ['will-navigate', 'will-frame-navigate', 'will-redirect', 'will-attach-webview']) {
      contents.on(name, (event) => event.preventDefault());
    }
  });
}

module.exports = { allowedUrl, lockDown };
