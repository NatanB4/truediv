import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const manifest = JSON.parse(readFileSync(new URL('../overlay/package.json', import.meta.url), 'utf8'));

test('the overlay and its lockfile declare release 1.1.11', () => {
  const lock = JSON.parse(readFileSync(new URL('../overlay/package-lock.json', import.meta.url), 'utf8'));
  assert.deepEqual([manifest.version, lock.version, lock.packages[''].version], ['1.1.11', '1.1.11', '1.1.11']);
});

test('the installed license notices include and reference the OpenCV exception', () => {
  assert.ok(
    manifest.build.extraResources.some(
      ({ from, to }) => from === '../LICENSE-EXCEPTION' && to === 'licenses/LICENSE-EXCEPTION',
    ),
  );
  const notices = readFileSync(new URL('../overlay/THIRD_PARTY.md', import.meta.url), 'utf8');
  assert.match(notices, /`LICENSE-EXCEPTION`/);
});

test('the OpenCV exception limits the source exemption and lets modifiers remove it', () => {
  const exception = readFileSync(new URL('../LICENSE-EXCEPTION', import.meta.url), 'utf8').replace(/\s+/g, ' ');
  assert.match(
    exception,
    /section 7.*The licensors of TrueDiv grant you permission to combine TrueDiv with OpenCV \(or a modified version of OpenCV\).*Intel Simplified Software License.*distribute the resulting combination/,
  );
  assert.match(
    exception,
    /Corresponding Source for the combination need not include the source code for OpenCV or the Intel IPP-ICV components\./,
  );
  assert.ok(
    exception.includes(
      'You must obey the GNU General Public License in all respects for all of the code used other than OpenCV and the Intel IPP-ICV components.',
    ),
  );
  assert.ok(
    exception.includes(
      'If you modify this program, you may extend this exception to your version, but you are not obligated to do so. ' +
        'If you do not wish to do so, delete this exception statement from your version.',
    ),
  );
});

test('the repository includes the GNU GPL v3 text', () => {
  const license = readFileSync(new URL('../LICENSE', import.meta.url), 'utf8').replace(/\r\n/g, '\n');
  assert.match(license, /^ *GNU GENERAL PUBLIC LICENSE\n *Version 3, 29 June 2007\n/);
  const sha256 = createHash('sha256').update(license).digest('hex');
  assert.equal(sha256, '3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986');
});

test('the overlay declares GPL-3.0-or-later', () => {
  assert.equal(manifest.license, 'GPL-3.0-or-later');
});

test('the overlay build includes the repository LICENSE', () => {
  assert.ok(manifest.build.extraResources.some(({ from, to }) => from === '../LICENSE' && to === 'licenses/LICENSE'));
});
