const VERSION = /^(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}(?![\s\S])/;
export const DISMISSED_VERSION = 'truediv.dismissedRelease';

function parts(value) {
  return typeof value === 'string' && value.length <= 128 && VERSION.test(value) ? value.split('.').map(BigInt) : null;
}

function newer(candidate, previous) {
  for (let i = 0; i < candidate.length; i += 1) {
    if (candidate[i] !== previous[i]) return candidate[i] > previous[i];
  }
  return false;
}

export function availableRelease(latest, running, dismissed) {
  const candidate = parts(latest);
  const current = parts(running);
  const ignored = parts(dismissed);
  return candidate && current && newer(candidate, current) && (!ignored || newer(candidate, ignored)) ? latest : null;
}
