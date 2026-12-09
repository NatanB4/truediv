// What pages cannot do: use browser permissions, download, leave the app, or fetch anything other than a
// local file. The page only talks to the main process through preload. Only the main process can open the fixed
// GitHub release page or the reading report form after a guarded IPC request.
// Applies to every page the app creates, in addition to the index.html CSP.
const path = require('node:path');
const { fileURLToPath, pathToFileURL } = require('node:url');

// Internal schemes: image embedded in CSS and development DevTools.
const INTERNAL = ['data:', 'devtools:'];
const READING_ISSUE = 'https://github.com/NatanB4/truediv/issues/new?template=leitura-errada.yml';
const LATEST_RELEASE = 'https://github.com/NatanB4/truediv/releases/latest';
const READING_URL_LIMIT = 2081; // Windows limit for Electron's external browser API.
const READING_DESTINATION = new URL(READING_ISSUE);

// Is the URL's file inside one of these folders?
function inside(url, folders) {
  try {
    const file = path.resolve(fileURLToPath(url)).toLowerCase();
    return folders.some((folder) => file.startsWith(`${path.resolve(folder).toLowerCase()}${path.sep}`));
  } catch {
    return false;
  }
}

// Local disk files only. `file://server/share` (and `file:////server`) is a network share: opening an icon
// from there would give the player's Windows credentials to the server. Outside the disk, allow only the app itself (`root`) and its
// data folders (`folders`): AppData redirected to the network, common in companies, holds the icons.
function allowedUrl(url, root, platform = process.platform, folders = []) {
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    return false;
  }
  if (INTERNAL.includes(parsed.protocol)) return true;
  if (parsed.protocol !== 'file:') return false;
  if (parsed.href.startsWith(root)) return true; // the app's own files
  if (inside(parsed.href, folders)) return true;
  if (parsed.host) return false;
  return platform === 'win32' ? /^\/[A-Za-z]:\//.test(parsed.pathname) : !parsed.pathname.startsWith('//');
}

function allowedReadingIssue(url) {
  if (typeof url !== 'string' || url.length > READING_URL_LIMIT || !url.startsWith(`${READING_ISSUE}&`)) return false;
  try {
    const parsed = new URL(url);
    const keys = ['template', 'version', 'language', 'resolution', 'map', 'flags', 'attachment', 'items'];
    return (
      parsed.origin === READING_DESTINATION.origin &&
      parsed.pathname === READING_DESTINATION.pathname &&
      parsed.href.length <= READING_URL_LIMIT &&
      !parsed.hash &&
      !url.includes('#') &&
      parsed.searchParams.size === keys.length &&
      keys.every((key) => parsed.searchParams.getAll(key).length === 1)
    );
  } catch {
    return false;
  }
}

// `page`: path to index.html. `folders`: app data folders.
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

module.exports = { LATEST_RELEASE, READING_ISSUE, READING_URL_LIMIT, allowedUrl, allowedReadingIssue, lockDown };
