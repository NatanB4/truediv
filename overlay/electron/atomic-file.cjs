// Escrita atômica (F19): o conteúdo vai para um temporário na mesma pasta, é confirmado no disco (fsync) e só então troca de
// nome com o original. Queda de energia, disco cheio ou processo morto no meio deixam o arquivo antigo inteiro.
const realFs = require('node:fs');

// Antivírus ou indexador com o arquivo aberto por um instante: o rename do Windows falha e passa logo depois.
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

// Lança se não gravar; o original fica como estava e o temporário não sobra. Não cria pasta: a que sumiu é erro.
function writeFileAtomic(file, data, { fs = realFs, wait = pause } = {}) {
  const temp = `${file}.truediv-tmp`; // nome fixo: o que sobrar de um processo morto no meio é regravado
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
      // o temporário nem chegou a existir
    }
    throw error;
  }
}

module.exports = { writeFileAtomic };
