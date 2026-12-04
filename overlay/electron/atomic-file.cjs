// Atomic write (F19): the contents go into a temporary file in the same folder and are flushed to disk (fsync) before it replaces
// the original by renaming. A power outage, a full disk, or a process dying midway leaves the old file intact.
const realFs = require('node:fs');

// An antivirus or indexer briefly holds the file open: Windows rename fails, then succeeds shortly afterward.
const BUSY = ['EPERM', 'EACCES', 'EBUSY'];
const RETRIES = 5;
const WAIT_MS = 20;

function pause(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

function rename(fs, from, to, wait) {
  for (let left = RETRIES; ; left -= 1) {
    try {
      fs.renameSync(from, to);
      return;
    } catch (error) {
      if (!left || !BUSY.includes(error.code)) throw error;
      wait(WAIT_MS);
    }
  }
}

// Throws if the write fails, leaving the original intact and no temporary file behind. Missing folders are errors and are never created.
function writeFileAtomic(file, data, { fs = realFs, wait = pause } = {}) {
  const temp = `${file}.truediv-tmp`; // fixed name: overwrite anything left by a process that died midway
  try {
    const fd = fs.openSync(temp, 'w');
    try {
      fs.writeFileSync(fd, data);
      fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
    rename(fs, temp, file, wait);
  } catch (error) {
    try {
      fs.unlinkSync(temp);
    } catch {
      // the temporary file never came into existence
    }
    throw error;
  }
}

module.exports = { writeFileAtomic };
