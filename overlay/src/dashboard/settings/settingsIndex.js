// Índice puro das seções e configurações pesquisáveis (sem Vue nem DOM).
// Testado em tools/dashboard_interactions_test.mjs.
export const GROUPS = ['Aparência', 'Operação', 'Sistema'];

export const SECTIONS = [
  {
    id: 'visual',
    group: 'Aparência',
    label: 'Overlay & Visual',
    subtitle: 'Modo de exibição, tema, opacidade, escala de fonte e posição na tela.',
    icon: 'colors-swatch',
    keywords:
      'overlay visual modo estendido compacto minimo tema grafite azulado preto opacidade transparencia fonte tamanho escala posicao canto monitor movimento janela dica loot',
  },
  {
    id: 'mascot',
    group: 'Aparência',
    label: 'Mascote (Breu)',
    subtitle: 'Exibição do gatinho, sons, volume, guia e alerta de inventário quase cheio.',
    icon: 'sparkles',
    keywords: 'mascote breu gato som volume audio guia inventario cheio dicas escondidas silenciado',
  },
  {
    id: 'capture',
    group: 'Operação',
    label: 'Captura & Jogo',
    subtitle: 'Arquivo Client.txt do Path of Exile 2 e tecla configurada do inventário.',
    icon: 'camera',
    keywords: 'captura jogo client.txt log tecla inventario atalho poe2',
  },
  {
    id: 'prices',
    group: 'Operação',
    label: 'Preços & Cotações',
    subtitle: 'Fonte de cotações (poe.ninja ou comunitário) e atualização do cache.',
    icon: 'coins',
    keywords: 'precos cotacoes poe.ninja comunitario atualizar cache divine exalted liga categorias',
  },
  {
    id: 'sessions',
    group: 'Operação',
    label: 'Sessões',
    subtitle: 'Histórico de sessões, pausa no Hideout e comportamento ao abrir o app.',
    icon: 'clock',
    keywords: 'sessoes sessao hideout pausa abrir app continuar nova historico recibo renomear excluir',
  },
  {
    id: 'privacy',
    group: 'Sistema',
    label: 'Privacidade',
    subtitle: 'Envio opcional e anônimo de recortes rotulados para melhorar o leitor.',
    icon: 'shield',
    keywords: 'privacidade envio recorte rotulo consentimento anonimo opt-in',
  },
  {
    id: 'backups',
    group: 'Sistema',
    label: 'Cópias de segurança',
    subtitle: 'Backups locais do banco SQLite e restauração segura.',
    icon: 'archive',
    keywords: 'copias seguranca backup banco sqlite restaurar',
  },
  {
    id: 'data',
    group: 'Sistema',
    label: 'Dados & Diagnóstico',
    subtitle: 'Espaço em disco, retenção de capturas e relatório local de problema.',
    icon: 'database',
    keywords: 'dados diagnostico disco retencao capturas relatorio apagar limpar proteger',
  },
];

export const SETTING_INDEX = [
  { id: 'visual-preview', sectionId: 'visual', label: 'Prévia do overlay com dados de exemplo', keywords: 'previa overlay visual ao vivo' },
  { id: 'visual-mode', sectionId: 'visual', label: 'Modo do overlay (Estendido, Compacto, Mínimo)', keywords: 'modo estendido compacto minimo barra layout' },
  { id: 'visual-theme', sectionId: 'visual', label: 'Fundo do overlay (Grafite ou Azulado)', keywords: 'fundo tema cor grafite preto azulado' },
  { id: 'visual-motion', sectionId: 'visual', label: 'Movimento e animações', keywords: 'movimento animacao reduzido completo transicoes acessibilidade' },
  { id: 'visual-opacity', sectionId: 'visual', label: 'Opacidade e contorno automático', keywords: 'opacidade transparencia contorno legibilidade' },
  { id: 'visual-font', sectionId: 'visual', label: 'Tamanho da fonte do overlay', keywords: 'tamanho fonte texto escala px porcentagem' },
  {
    id: 'visual-position',
    sectionId: 'visual',
    label: 'Posição do overlay no monitor',
    keywords: 'posicao tela monitor canto superior inferior centro centralizado',
  },
  { id: 'visual-loot-tip', sectionId: 'visual', label: 'Dica do loot no overlay', keywords: 'dica loot mostrar de novo visivel' },
  { id: 'visual-window', sectionId: 'visual', label: 'Janela: Mostrar o overlay', keywords: 'janela mostrar overlay trazer tela minimizado' },
  {
    id: 'mascot-show',
    sectionId: 'mascot',
    label: 'Mostrar ou ocultar o mascote (Breu)',
    keywords: 'mostrar esconder ocultar breu mascote gato triste dicas escondidas reativar sessao',
  },
  { id: 'mascot-sound', sectionId: 'mascot', label: 'Sons e volume do Breu', keywords: 'som audio volume miado efeitos exemplos' },
  { id: 'mascot-cells', sectionId: 'mascot', label: 'Aviso de inventário quase cheio', keywords: 'inventario cheio espacos livres celulas alerta' },
  { id: 'mascot-guide', sectionId: 'mascot', label: 'Guia da primeira sessão (Rever o guia do Breu)', keywords: 'guia primeira sessao rever breu' },
  { id: 'ui-sound', sectionId: 'visual', label: 'Sons da interface e volume', keywords: 'som sons audio volume clique interface silenciar mudo' },
  { id: 'capture-log', sectionId: 'capture', label: 'Caminho do Client.txt do jogo', keywords: 'client.txt log caminho pasta poe2 steam trocar' },
  {
    id: 'capture-key',
    sectionId: 'capture',
    label: 'Tecla do inventário',
    keywords: 'tecla atalho inventario abrir confirmar salvar nao enviar aviso risco regras ggg conta',
  },
  {
    id: 'prices-source',
    sectionId: 'prices',
    label: 'Fonte de cotações (poe.ninja / Comunitário)',
    keywords: 'fonte preco cotacao poe.ninja comunitario usuarios',
  },
  { id: 'prices-status', sectionId: 'prices', label: 'Status e atualização de preços', keywords: 'atualizar precos cache data categorias liga' },
  { id: 'sessions-pause', sectionId: 'sessions', label: 'Pausar tempo no Hideout', keywords: 'pausar hideout tempo ocioso div/h' },
  {
    id: 'sessions-list',
    sectionId: 'sessions',
    label: 'Sessões e comportamento ao abrir o app',
    keywords: 'sessoes abrir continuar nova historico recibo renomear excluir',
  },
  { id: 'privacy-upload', sectionId: 'privacy', label: 'Envio anônimo de recortes rotulados', keywords: 'privacidade envio recorte rotulo consentimento' },
  { id: 'backups-list', sectionId: 'backups', label: 'Cópias de segurança do banco', keywords: 'backup copia seguranca sqlite restaurar fazer copia' },
  { id: 'data-support', sectionId: 'data', label: 'Relatar um problema (Dados e suporte)', keywords: 'relatar problema relatorio zip suporte diagnostico' },
  {
    id: 'data-retention',
    sectionId: 'data',
    label: 'Retenção de capturas e relatório local',
    keywords: 'dados disco retencao capturas apagar relatorio proteger dias',
  },
];

const SECTION_MAP = Object.fromEntries(SECTIONS.map((s) => [s.id, s]));

export function normalizeQuery(value) {
  return String(value ?? '')
    .trim()
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '');
}

export function resolveSectionId(id) {
  return typeof id === 'string' && SECTION_MAP[id] ? id : SECTIONS[0].id;
}

export function sectionById(id) {
  return SECTION_MAP[resolveSectionId(id)];
}

export function groupedSections() {
  return GROUPS.map((group) => ({
    group,
    items: SECTIONS.filter((s) => s.group === group),
  }));
}

export function searchSettings(query) {
  const normalized = normalizeQuery(query);
  if (!normalized) return [];
  const terms = normalized.split(/\s+/);
  return SETTING_INDEX.filter((entry) => {
    const section = SECTION_MAP[entry.sectionId];
    const haystack = normalizeQuery(`${entry.label} ${entry.keywords} ${section?.label || ''} ${section?.group || ''}`);
    return terms.every((term) => haystack.includes(term));
  }).map((entry) => ({
    ...entry,
    section: SECTION_MAP[entry.sectionId],
  }));
}
