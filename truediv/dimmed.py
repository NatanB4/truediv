"""Célula esmaecida pelo filtro de busca do inventário.

Com texto na busca do inventário, o jogo escurece os itens que não batem: a célula inteira (arte, pilha e
algarismo romano) fica com ~1/4 do brilho, sobre um fundo azul-marinho. O item continua no inventário e
conta como loot. A correlação aguenta ganho e deslocamento, mas os cortes absolutos não: o romano exige
branco >= 190, a pilha corta o cinza do canto, e a arte com 1/4 do contraste perde para artes escuras
parecidas. `brighten` desfaz o ganho (tira o fundo e estica o canal mais claro até 255);
quem lê a célula tenta de novo com ela quando a leitura normal falha ou não enxerga o romano.

Origem dos limiares: 68 células monetárias rotuladas como esmaecidas.
- p99 do canal mais claro no miolo da célula: esmaecidos 60–128 (dois níveis de esmaecimento entre
  prints); monetários normais do mesmo lote 137–255 (5% abaixo de 186). DIM_MAX = 140 cobre os 68 com
  folga de ~10% e fica abaixo de quase todo monetário normal. Célula escura normal (pedaço de item grande,
  equipamento escuro) também passa no teste: por isso o caminho esmaecido é só uma segunda tentativa.
- Desvio padrão do canal mais variado no miolo: esmaecidos >= 9,3 (MIN_STD = 8); células lisas escuras
  dos prints nativos ficam em ~1,5. Média azul - vermelho: esmaecidos >= -6,6 (Vaal Orb, arte vermelha;
  MIN_BLUE_MINUS_RED = -12); célula de fundo vermelho (requisito não cumprido) fica em -20 a -41. Os dois
  cortes tiram dos prints nativos (sem esmaecimento) a maior parte das segundas leituras inúteis.
- DIM_RECHECK_BELOW = 0,87: nas células esmaecidas rotuladas (amostras de medição), as leituras normais
  erradas fora de família tinham nota 0,834 (Greater Essence of Enhancement lida como Abrasion) e 0,861
  (Whetstone lida como Vaal Infuser); das 97 certas, 44 ficam abaixo de 0,87 e em todas a célula clara
  concorda (a leitura fica). Acima disso, nenhuma segunda leitura: a do r2 em toda célula esmaecida trocava
  a pilha boa da primeira leitura (Vaal Orb 20 lido como 2) e custava ~25 ms nos prints esmaecidos.
- Triagem do leitor monetário (NCC 24x24) na célula com o brilho de volta, melhor monetário: esmaecidos
  0,85 no p5 (0,77 e 0,59 os menores, dois Omens que o catálogo de moedas já lê sem esmaecimento); nas
  células escuras que passam no teste dos 12 prints nativos, mediana 0,70. DIM_COARSE_MIN = 0,75
  corta metade dos NCC finos nos nativos sem perder esmaecido lido. Baixado para 0,70 no r4: uma Exalted Orb
  esmaecida na amostra de medição lote 03 (pilha 7) ficava em 0,721 na triagem e 0,806 no NCC fino.
- Ajuste da célula esmaecida contra a mesma moeda sem esmaecimento (mesma resolução): ganho por canal
  0,14–0,36 e fundo somado de ~20 no azul e ~3 no verde e no vermelho, quase sem mistura entre canais.
- Segunda leitura do catálogo de moedas só com correlação >= unstacked_min_confidence (0,83): nos 68, as
  leituras certas da célula clara ficaram em 0,80–0,95 (as duas abaixo de 0,83 o monetário lê), e um
  ícone de fora do catálogo esmaecido (teste sintético) passava a 0,77 apoiado num "1" da arte esticada.
  No r4 a segunda leitura também vale de 0,76 a 0,83 quando a célula clara lê pilha de 2 dígitos ou mais
  (DIM_STACKED_MIN): Scroll of Wisdom de pilha 26 esmaecido na amostra de medição, 0,825.
"""
import cv2
import numpy as np

DIM_MAX = 140  # p99 do canal mais claro no miolo: acima disso a célula não está esmaecida
_BRIGHT_FRACTION = 0.01  # o p99 acima: mais de 1% dos pixels passa de DIM_MAX
MIN_STD = 8.0  # desvio do canal mais variado no miolo: abaixo, célula lisa (sem arte)
MIN_BLUE_MINUS_RED = -12.0  # média azul - vermelho: abaixo, fundo vermelho de requisito não cumprido
DIM_RECHECK_BELOW = 0.87  # leitura do catálogo fora de família com nota abaixo disso ganha a segunda leitura
DIM_COARSE_MIN = 0.70  # triagem do leitor monetário na célula clara: abaixo, sem NCC fino (custo)
DIM_STACKED_MIN = 10  # pilha lida na célula clara que sustenta a segunda leitura abaixo da correlação sem pilha
_MARGIN = 0.08  # borda da célula fora do teste (moldura da grade)
_FLOOR_PCT = 2.0  # fundo: percentil baixo da própria célula
_TOP_PCT = 99.5  # o que vira 255 depois de tirar o fundo
_MAX_GAIN = 6.0  # célula quase vazia não vira ruído esticado
# Item escuro e sem cor (amostra de medição: The Adorned e Ryslatha's Coil, a arte toda em cinza; saturação mediana 44 e 37 no
# recorte clareado). Os esmaecidos pelo filtro de busca mantêm a cor (medida em unique_art._grey_scores).
GREY_SAT_MAX = 60.0
_GREY_LIT, _GREY_MIN_PIXELS = 60, 200  # pixel claro (V do HSV) e o mínimo deles para medir
_GREY_TOP_PCT = 33.0  # grey_art: fração mais clara da parte visível, tomada como a arte


def _interior(cell: np.ndarray) -> np.ndarray:
    h, w = cell.shape[:2]
    dy, dx = round(h * _MARGIN), round(w * _MARGIN)
    return cell[dy:h - dy, dx:w - dx]


def is_dimmed(cell: np.ndarray) -> bool:
    """Item esmaecido: miolo escuro (quase nada acima de DIM_MAX), com arte (contraste) e sem o fundo
    vermelho de requisito não cumprido. Barato (~10 µs): só nas células que a leitura normal não resolveu."""
    return _dark(cell, MIN_BLUE_MINUS_RED)


def is_dark(cell: np.ndarray) -> bool:
    """O mesmo teste sem o corte do fundo vermelho: miolo escuro e com arte. Para a peça com tooltip por cima
    (unique_art._dimmed_scores), já sem a parte coberta: o fundo vermelho de requisito não cumprido não impede
    que o jogo desenhe a arte escura e sem cor (amostra de medição: Atziri's Disdain, média azul - vermelho de -26)."""
    return _dark(cell, -255.0)


def _dark(cell: np.ndarray, min_blue_minus_red: float) -> bool:
    inner = np.ascontiguousarray(_interior(cell)[::2, ::2])  # um pixel em quatro basta para as três medidas
    if inner.size == 0:
        return False
    b, g, r = cv2.split(inner)
    brightest = cv2.max(cv2.max(b, g), r)
    if cv2.countNonZero(cv2.compare(brightest, DIM_MAX, cv2.CMP_GT)) > _BRIGHT_FRACTION * brightest.size:
        return False
    mean, std = cv2.meanStdDev(inner)
    return float(std.max()) >= MIN_STD and float(mean[0, 0] - mean[2, 0]) >= min_blue_minus_red


def grey_art(cell: np.ndarray, keep: np.ndarray) -> bool:
    """A arte é cinza na célula como veio, medida só em `keep` (a parte fora do tooltip): mediana da saturação
    dos pixels mais claros (o terço de cima do brilho, que é a arte e não o fundo) abaixo de GREY_SAT_MAX. Serve
    para qualquer cor de fundo: clarear tinge a arte quando o fundo é o vermelho de requisito não cumprido
    (Atziri's Disdain na amostra de medição: ciano, saturação 63 depois de clareada; 20 na célula como veio)."""
    hsv = cv2.cvtColor(cell, cv2.COLOR_BGR2HSV)
    value, saturation = hsv[:, :, 2][keep], hsv[:, :, 1][keep]
    if value.size < 3 * _GREY_MIN_PIXELS:
        return False
    top = value >= np.percentile(value, 100 - _GREY_TOP_PCT)
    return float(np.median(saturation[top])) < GREY_SAT_MAX


def is_grey(bright: np.ndarray) -> bool:
    """Item que o jogo desenha escuro e sem cor (a arte em cinza sobre o fundo azul-marinho), medido no recorte
    já clareado (`brighten`): mediana da saturação dos pixels claros abaixo de GREY_SAT_MAX."""
    hsv = cv2.cvtColor(bright, cv2.COLOR_BGR2HSV)
    lit = hsv[:, :, 2] > _GREY_LIT
    return int(lit.sum()) >= _GREY_MIN_PIXELS and float(np.median(hsv[:, :, 1][lit])) < GREY_SAT_MAX


def brighten(image: np.ndarray, ref: np.ndarray | None = None, *, neutral: bool = False) -> np.ndarray:
    """`image` sem o esmaecimento, com o fundo e o ganho medidos em `ref` (a própria célula, por padrão;
    a região com folga do leitor monetário passa a célula dela como `ref`).

    Padrão (casamento e pilha): fundo por canal, que tira o azul somado pelo esmaecimento e devolve as
    cores da arte. `neutral=True` (algarismo romano): um fundo só para os três canais; o branco esmaecido
    continua neutro (com o fundo por canal ele vira amarelo e o corte de branco do romano perde traços)."""
    ref = image if ref is None else ref
    pixels = ref.reshape(-1, 3).astype(np.float32)
    if neutral:
        floor = np.float32(np.percentile(pixels.min(axis=1), _FLOOR_PCT))
    else:
        floor = np.percentile(pixels, _FLOOR_PCT, axis=0).astype(np.float32)
    top = float(np.percentile((pixels - floor).max(axis=1), _TOP_PCT))
    gain = min(_MAX_GAIN, 255.0 / max(top, 1.0))
    return np.clip((image.astype(np.float32) - floor) * gain, 0, 255).astype(np.uint8)


def prefer_dimmed(first, second, families: dict, member_of):
    """(item, nota) entre a leitura normal (`first`) e a da célula com o brilho de volta (`second`).
    Sem leitura normal, vale a segunda. Se as duas leram itens de fora da mesma família, vale a de nota
    maior: nas 121 células esmaecidas rotuladas nas amostras de medição em que as duas leram, a normal
    nunca acertou numa discordância dessas, e a clara acertou com nota maior em 2 (Whetstone x Vaal
    Infuser, Greater Essence of Enhancement x Abrasion). Item de família de artes iguais (Greater/Perfect:
    {tier: item}; "(Level N)": {nível: item}) sai pelo romano lido na célula clara (`member_of(família)`,
    que devolve o membro ou None)."""
    item, score = first
    other, other_score = second
    if item is None:
        item, score = other, other_score
    elif other is not None and other.id != item.id and other.id not in {i.id for i in families.get(item.id, {}).values()}:
        if other_score <= score:
            return first
        item, score = other, other_score
    family = families.get(item.id) if item is not None else None
    if family:  # tier fora da família do catálogo (ex.: Greater Orb of Transmutation): fica para o monetário
        item = member_of(family)
    return (item, score) if item is not None else (None, 0.0)


def numeral(cell: np.ndarray, read, read_dim=None) -> int | None:
    """Algarismo romano da célula esmaecida: o maior entre a versão de branco neutro e a de cores devolvidas
    (`read`: leitor de célula clara) e, com `read_dim`, a própria célula escura com limite relativo. Nos
    monetários esmaecidos de família nas amostras de medição, cada versão perde traços em alguns prints (níveis
    de esmaecimento diferentes) e nenhuma leu traço a mais; a escura pega o III de traço fino que as duas
    clareadas perdem (na amostra de medição web: Perfect Orb of Transmutation lido como Greater)."""
    levels = [read(brighten(cell, neutral=True)), read(brighten(cell))]
    if read_dim is not None:
        levels.append(read_dim(cell))
    return max((v for v in levels if v), default=None)


def dimmed_stack(cell: np.ndarray, read) -> int | None:
    """Pilha do item esmaecido: a leitura de maior nota entre a célula como veio, a versão com as cores
    devolvidas e a de branco neutro (`read(img, max_digits) -> (quantidade, lida, nota)`).

    Cada versão erra de um jeito: na célula escura, o corte baixo engorda a haste de um "1" com a arte
    (Armourer's Scrap "1" lido 4) ou junta o 0 com ela ("20" lido 29); na versão com cores, o fundo por canal
    amarela o número e o 0 some ("20" lido 2); a versão neutra pega traço da arte esticada como dígito a mais
    ("30" lido 311), e por isso lê no máximo 2 dígitos. A leitura certa tem a maior nota: nas 182 células
    esmaecidas rotuladas (amostras de medição), a regra acerta 178, uma a mais que a anterior (leitura
    normal primeiro, as clareadas só para confirmar) e sem errar nenhuma que ela acertava.
    Retorna None se só encontrou leituras fracas, ou 1 se não encontrou contador."""
    readings = [read(cell, None), read(brighten(cell), None), read(brighten(cell, neutral=True), 2)]
    found = [(score, quantity) for quantity, ok, score in readings if ok]
    if not found:
        return None if any(score > 0 for _, _, score in readings) else 1
    quantity = max(found, key=lambda r: r[0])[1]
    original, readable, score = readings[0]
    if quantity == 1 and original > 1 and not readable and score > 0:
        # Clarear pode preservar só uma haste do contador; peça concordância quando
        # a célula original encontrou outro número com pouca confiança.
        if sum(q == 1 for _, q in found) == 1:
            return None
    return quantity
