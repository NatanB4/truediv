import { t } from '../i18n/index.js';
// Sessão continuada sem perguntar (teve mapa há pouco): avisa uma vez, com "Começar nova" à mão.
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
        opening: true, // faz parte da fila da abertura: o guia do Breu espera ele sair
      };
    },
  );
}
