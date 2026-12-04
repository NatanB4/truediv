import { t } from '../i18n/index.js';
// Session resumed without asking (a map was run recently): notify once, with "Start new" within reach.
import { watch } from 'vue';
import { sessionName } from './sessions.js';

export function watchResumedSession(live, undoNotice) {
  let resumedShown = null;
  watch(
    () => live.session_resumed?.id ?? null,
    (id) => {
      if (id == null || id === resumedShown) return;
      resumedShown = id;
      undoNotice.value = {
        text: t('dashboard.resumedNotice.continuingWhichHadRecentMap', { name: sessionName(live.session_resumed) }),
        undo: { cmd: 'session_new' },
        action: t('dashboard.resumedNotice.startNew'),
        opening: true, // part of the startup queue: Breu's guide waits for it to clear
      };
    },
  );
}
