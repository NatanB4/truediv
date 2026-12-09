// The only bridge from the app to a browser. Both the record and the destination come from the main process.
const childProcess = require('node:child_process');
const fs = require('node:fs/promises');
const { O_RDONLY, O_WRONLY, O_CREAT, O_EXCL } = require('node:fs').constants;
const path = require('node:path');
const { isDeepStrictEqual } = require('node:util');
const { LATEST_RELEASE, READING_ISSUE, READING_URL_LIMIT, allowedReadingIssue } = require('./page-lockdown.cjs');
const { t } = require('./i18n.cjs');

const RECORD = /^rr-[0-9a-f]{32}-[0-9a-f]{32}$/;
const PNG = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
const FILES = ['grid.png', 'reading.json'];
const MISSING = '—';
const CONFIDENCE = {
  firm: 'readingReport.confidence.firm',
  approx: 'readingReport.confidence.approx',
  unknown: 'readingReport.confidence.unknown',
  unreadable: 'readingReport.confidence.unreadable',
  unknown_cells: 'readingReport.confidence.unknown_cells',
  stack_unverified: 'readingReport.confidence.stack_unverified',
  no_base: 'readingReport.confidence.no_base',
  tooltip_partial: 'readingReport.confidence.tooltip_partial',
  consumption_pending: 'readingReport.confidence.consumption_pending',
  mostly_unpriced: 'readingReport.confidence.mostly_unpriced',
  stale_base: 'readingReport.confidence.stale_base',
  estimated_counts: 'readingReport.confidence.estimated_counts',
  damaged: 'readingReport.confidence.damaged',
  league_unconfirmed: 'readingReport.confidence.league_unconfirmed',
  unpriced: 'readingReport.confidence.unpriced',
  unnamed_unique: 'readingReport.confidence.unnamed_unique',
  cost_unpriced: 'readingReport.confidence.cost_unpriced',
  wide_range: 'readingReport.confidence.wide_range',
  range_unknown: 'readingReport.confidence.range_unknown',
  damaged_price: 'readingReport.confidence.damaged_price',
  outside_range: 'readingReport.confidence.outside_range',
  low_volume: 'readingReport.confidence.low_volume',
  dismissed: 'readingReport.confidence.dismissed',
};

function text(value, limit) {
  return typeof value === 'string' && value.length <= limit && /^[\p{L}\p{N}_.,'’()+%& -]+$/u.test(value) ? value : MISSING;
}

function issueSummary(reading) {
  const seed = String(reading.map?.seed ?? '');
  const area = text(reading.map?.area, 100);
  const resolution = reading.resolution;
  const dimensions = Array.isArray(resolution) && resolution.length === 2 && resolution.every((v) => Number.isInteger(v) && v > 0 && v < 32768);
  const flags = Array.isArray(reading.confidence?.flags) ? reading.confidence.flags : [];
  const confidence = [...new Set([reading.confidence?.level, ...flags])];
  const fields = {
    version: text(reading.version, 128),
    language: text(reading.language, 16),
    resolution: dimensions ? resolution.join(' × ') : MISSING,
    map: /^\d{1,19}$/.test(seed) ? `${area} (${seed})` : area,
    flags:
      confidence
        .filter((flag) => typeof flag === 'string' && Object.hasOwn(CONFIDENCE, flag))
        .map((flag) => t(CONFIDENCE[flag]))
        .join(', ') || MISSING,
    attachment: t('readingReport.attachment'),
  };
  const items = [];
  for (const item of reading.items ?? []) {
    const name = text(item.name, 160);
    if (name !== MISSING) items.push(`${Number.isSafeInteger(item.quantity) && item.quantity >= 0 ? item.quantity : '?'}× ${name}`);
  }

  const urlOf = (list) => `${READING_ISSUE}&${new URLSearchParams({ ...fields, items: list })}`;
  if (urlOf('…').length > READING_URL_LIMIT) return null;
  let list = items.join(', ') || MISSING;
  if (urlOf(list).length > READING_URL_LIMIT) {
    const joined = [];
    for (const item of items) {
      const next = [...joined, item].join(', ');
      if (urlOf(`${next}, …`).length > READING_URL_LIMIT) break;
      joined.push(item);
    }
    list = joined.length ? `${joined.join(', ')}, …` : '…';
  }
  return { fields: { ...fields, items: list }, url: urlOf(list) };
}

async function openAllowedExternal(shell, url, purpose) {
  const allowed = purpose === 'release' ? url === LATEST_RELEASE : purpose === 'reading-report' && allowedReadingIssue(url);
  if (!allowed) return false;
  await shell.openExternal(url);
  return true;
}

async function openReadingIssue(shell, url) {
  return openAllowedExternal(shell, url, 'reading-report');
}

async function directory(folder) {
  if (!(await fs.lstat(folder)).isDirectory()) throw new Error('Expected a local directory');
}

function localPath(candidate) {
  if (candidate.replace(/\\/g, '/').startsWith('//')) throw new Error('Reading reports require a local drive');
  return candidate;
}

async function requireLocalDrive(root) {
  if (process.platform !== 'win32') return;
  if (!/^[a-z]:\\$/i.test(root)) throw new Error('Reading reports require a local drive');
  // DriveInfo.DriveType calls GetDriveTypeW without probing the root with lstat or realpath.
  const system = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32');
  const powershell = path.join(system, 'WindowsPowerShell', 'v1.0', 'powershell.exe');
  const args = ['-NoProfile', '-NonInteractive', '-Command', "[int]([System.IO.DriveInfo]::new('" + root + "').DriveType)"];
  await new Promise((resolve, reject) => {
    childProcess.execFile(powershell, args, { cwd: system, windowsHide: true, timeout: 5000, maxBuffer: 1024 }, (error, stdout) => {
      if (error || !['2', '3', '6'].includes(stdout.trim())) reject(new Error('Reading reports require a local drive'));
      else resolve();
    });
  });
}

// Validate and resolve each ancestor before probing its descendants.
async function resolveLocalFolder(folder) {
  const absolute = path.resolve(localPath(folder));
  let current = localPath(path.parse(absolute).root);
  await requireLocalDrive(current);
  const parts = path.relative(current, absolute).split(path.sep).filter(Boolean);
  for (let index = -1; index < parts.length; index += 1) {
    const candidate = index < 0 ? current : path.join(current, parts[index]);
    try {
      await directory(candidate);
    } catch (error) {
      if (error.code !== 'ENOENT' || index < 0) throw error;
      return path.join(current, ...parts.slice(index));
    }
    try {
      const resolved = localPath(await fs.realpath(candidate));
      const resolvedRoot = path.parse(resolved).root;
      if (resolvedRoot.toUpperCase() !== path.parse(current).root.toUpperCase()) await requireLocalDrive(resolvedRoot);
      current = resolved;
    } catch (error) {
      if (index < 0 || !['EPERM', 'EACCES'].includes(error.code)) throw error;
      // lstat already checked the directory without following symlinks or junctions.
      current = candidate;
    }
  }
  return current;
}

async function read(file, limit) {
  const info = await fs.lstat(file);
  if (!info.isFile() || info.size > limit) throw new Error('Invalid reading record file');
  const handle = await fs.open(file, O_RDONLY);
  try {
    const opened = await handle.stat();
    if (!opened.isFile() || opened.ino !== info.ino || opened.dev !== info.dev) throw new Error('Reading record changed');
    const data = Buffer.alloc(info.size);
    let offset = 0;
    while (offset < data.length) {
      const { bytesRead } = await handle.read(data, offset, data.length - offset);
      if (!bytesRead) throw new Error('Incomplete reading record file');
      offset += bytesRead;
    }
    return data;
  } finally {
    await handle.close();
  }
}

async function readPair(parent, id) {
  const folder = path.join(parent, id);
  await directory(parent);
  await directory(folder);
  return Promise.all([read(path.join(folder, FILES[0]), 32 * 1024 * 1024), read(path.join(folder, FILES[1]), 256 * 1024)]);
}

async function saveReport(parent, id, files) {
  parent = await resolveLocalFolder(parent);
  await fs.mkdir(parent, { recursive: true });
  parent = await resolveLocalFolder(parent);
  const reading = JSON.parse(files[1]);
  delete reading.storage;
  const report = { format: reading.format, storage: 'report', ...reading };
  const bytes = [files[0], Buffer.from(JSON.stringify(report, null, 2) + '\n')];
  const folder = path.join(parent, id);
  try {
    const existing = await readPair(parent, id);
    const { storage, ...data } = JSON.parse(existing[1]);
    if ((storage === undefined || storage === 'report') && existing[0].equals(files[0]) && isDeepStrictEqual(data, reading)) return folder;
    throw new Error('A different reading report already exists');
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  const tmp = await fs.mkdtemp(path.join(parent, '.rr-'));
  try {
    for (const [index, name] of FILES.entries()) {
      const handle = await fs.open(path.join(tmp, name), O_WRONLY | O_CREAT | O_EXCL, 0o600);
      try {
        await handle.writeFile(bytes[index]);
        await handle.sync();
      } finally {
        await handle.close();
      }
    }
    await fs.rename(tmp, folder);
  } finally {
    for (const name of FILES) await fs.rm(path.join(tmp, name), { force: true });
    await fs.rmdir(tmp).catch((error) => {
      if (error.code !== 'ENOENT') throw error;
    });
  }
  return folder;
}

function createReadingReports({ root, app, shell, log = () => {} }) {
  const previews = () => path.join(app.isPackaged ? app.getPath('userData') : root, 'data', 'reading-records');
  const output = () => (app.isPackaged ? path.join(app.getPath('userData'), 'reports') : path.join(root, 'data', 'reports'));
  const prepared = new WeakMap();
  const saving = new Map();
  const valid = (id) => typeof id === 'string' && id.length === 68 && RECORD.test(id);

  async function open(id, request) {
    try {
      const folder = await saveReport(output(), id, request.files);
      shell.showItemInFolder(path.join(folder, FILES[0]));
      return await openReadingIssue(shell, request.url);
    } catch (error) {
      log(`Reading report could not be opened (${error.code ?? error.name}).`);
      return false;
    }
  }

  return {
    async preview(sender, id) {
      if (!valid(id)) return null;
      const request = { id };
      prepared.set(sender, request);
      try {
        const files = await readPair(await resolveLocalFolder(previews()), id);
        if (!files[0].subarray(0, PNG.length).equals(PNG) || prepared.get(sender) !== request) return null;
        const summary = issueSummary(JSON.parse(files[1].toString('utf8')));
        if (!summary || !allowedReadingIssue(summary.url)) return null;
        const { fields, url } = summary;
        Object.assign(request, { files, url });
        return { image: `data:image/png;base64,${files[0].toString('base64')}`, fields };
      } catch (error) {
        log(`Reading report preview failed (${error.code ?? error.name}).`);
        return null;
      }
    },
    async confirm(sender, id) {
      if (!valid(id)) return false;
      const request = prepared.get(sender);
      if (request?.id !== id || !request.files || !allowedReadingIssue(request.url)) return false;
      let pending = saving.get(id);
      if (!pending) {
        pending = { request, result: open(id, request).finally(() => saving.delete(id)) };
        saving.set(id, pending);
      } else if (request.url !== pending.request.url || !request.files.every((file, index) => file.equals(pending.request.files[index]))) {
        prepared.delete(sender);
        return 'stale';
      }
      const opened = await pending.result;
      if (opened && prepared.get(sender) === request) prepared.delete(sender);
      return opened;
    },
  };
}

module.exports = { issueSummary, openAllowedExternal, openReadingIssue, createReadingReports };
