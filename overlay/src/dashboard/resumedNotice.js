// Sessão continuada sem perguntar (teve mapa há pouco): avisa uma vez, com "Começar nova" à mão.
import { watch } from 'vue';

export function watchResumedSession(live, undoNotice) {
  let resumedShown = null;
  watch(
    () => live.session_resumed?.id ?? null,
    (id) => {
      if (id == null || id === resumedShown) return;
      resumedShown = id;
      undoNotice.value = {
        text: `Continuando a sessão "${live.session_resumed.name}", que teve mapa há pouco.`,
        undo: { cmd: 'session_new' },
        action: 'Começar nova',
        opening: true, // faz parte da fila da abertura: o guia do Breu espera ele sair
      };
    },
  );
}
