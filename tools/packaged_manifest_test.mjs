import assert from 'node:assert/strict';
import { readdirSync } from 'node:fs';
import Module, { createRequire } from 'node:module';
import { join } from 'node:path';
import { test } from 'node:test';
import { bootMain, ELECTRON_DIR } from './electron_main_kit.mjs';

const require = createRequire(import.meta.url);
const manifestPath = require.resolve('../overlay/package.json');
const manifest = require(manifestPath);
const { name, private: isPrivate, type, version, license, description, main, dependencies } = manifest;
const packagedManifest = { name, private: isPrivate, type, version, license, description, main, dependencies };

test('the packaged main process uses TrueDiv for native dialogs', async () => {
  const { app } = await bootMain({ packaged: true, modules: { '../package.json': packagedManifest } });
  assert.equal(app.name, 'TrueDiv');
});

test('the app name helper handles the packaged manifest and honors the build product name', () => {
  const { getAppName } = require('../overlay/electron/app-name.cjs');
  assert.equal(getAppName(packagedManifest), 'TrueDiv');
  assert.equal(getAppName({ ...packagedManifest, build: { productName: 'Custom Name' } }), 'Custom Name');
});

test('Electron runtime modules load without reading stripped manifest fields', async () => {
  const guardedManifest = new Proxy(packagedManifest, {
    get(target, field, receiver) {
      assert.ok(Object.hasOwn(target, field), `Packaged package.json has no ${String(field)} field`);
      return Reflect.get(target, field, receiver);
    },
  });
  const manifestModule = require.cache[manifestPath];
  const load = Module._load;
  manifestModule.exports = guardedManifest;
  try {
    const { electron } = await bootMain({ packaged: true });
    const electronStub = { ...electron, contextBridge: { exposeInMainWorld() {} } };
    Module._load = (name, ...args) => (name === 'electron' ? electronStub : load.call(Module, name, ...args));
    for (const file of readdirSync(ELECTRON_DIR, { recursive: true })) {
      if (file !== 'main.cjs' && /\.[cm]?js$/.test(file)) require(join(ELECTRON_DIR, file));
    }
  } finally {
    Module._load = load;
    manifestModule.exports = manifest;
  }
});
