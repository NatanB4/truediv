// Notice in the box that links to a map: open the map in the active session and focus the control that resolves it
// ("Choose baseline" or the first crop to label), in the "Review profit" panel.
import { nextTick } from 'vue';

const NOTICE_TARGETS = { base: '[data-focus="choose-base"]', label: '[data-focus="unread-cell"]' };

export async function openNoticeRun(run, action, { view, sessions, mapsRange, selected }) {
  if (!run) return;
  [view.value, sessions.choice.value, mapsRange.value] = ['maps', 'active', 'all'];
  await nextTick(); // switching periods reloads history and clears selection: select afterward
  selected.value = `${run.started_at}|${run.seed}`;
  const selector = NOTICE_TARGETS[action];
  for (let tries = 0; selector && tries < 20; tries += 1) {
    const target = document.querySelector(selector); // the panel arrives with the run_check response
    if (target) {
      target.scrollIntoView({ block: 'center' });
      target.focus();
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
}
