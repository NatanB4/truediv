// Opções e rótulos dos ajustes visuais do overlay: uma fonte só para o painel do próprio overlay (OverlayControls.vue) e
// para as Configurações da dashboard (settings/OverlayControlsV12.vue, VisualSection.vue e MascotSection.vue).
import { OUTLINE_BELOW } from '../settings.js';

export const THEMES = [
  { id: 'black', name: 'Grafite', swatch: '#09090b' },
  { id: 'original', name: 'Azulado', swatch: '#0c1018' },
];
export const MOTIONS = [
  { id: 'full', name: 'Completo', desc: 'Com transições' },
  {
    id: 'reduced',
    name: 'Reduzido',
    desc: 'Sem animações',
    help: 'Reduzido: sem brilho, tremida nem contagem animada (o mesmo que a opção do Windows).',
  },
];
export const LABELS = {
  mode: 'Modo do overlay',
  theme: 'Fundo do overlay',
  motion: 'Movimento',
  opacity: 'Opacidade',
  outline: `Abaixo de ${Math.round(OUTLINE_BELOW * 100)}%, o texto ganha contorno automático.`,
  font: 'Tamanho da fonte',
  position: 'Posição no monitor',
  positionHelp: 'Leva o overlay para um canto do monitor onde ele está. Também dá para arrastar pela barra do topo.',
  sound: 'Sons do Breu',
  soundHelp: 'Acompanha dicas fora do mapa.',
  volume: 'Volume',
};
