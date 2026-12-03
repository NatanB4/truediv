// Modos do overlay: um papel por modo (mínimo para o mapa, compacto para um relance,
// estendido = compacto + loot).
export const MODES = ['extended', 'compact', 'minimal'];
export const MODE_LABEL = { extended: 'estendido', compact: 'compacto', minimal: 'mínimo' };
export const MODE_NAME = { extended: 'Estendido', compact: 'Compacto', minimal: 'Mínimo' };
export const NEXT_MODE = { extended: 'compact', compact: 'minimal', minimal: 'extended' };
