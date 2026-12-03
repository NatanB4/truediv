"""Frases do Client.txt do PoE 2 que mudam com o idioma do cliente, e as que não mudam.

Fixas em inglês em qualquer idioma (são linhas do motor do jogo, não texto da interface):
- `Generating level N area "<id>" with seed S`: o id da área é o interno (Map..., Hideout..., Abyss_...);
- `[SCENE] Set Source [<nome>]` e `[LOADING SCREEN] (<nome>) Duration = N seconds`: só o nome da área vem
  traduzido, e é o mesmo nas duas linhas da mesma área. O número usa ponto mesmo em português;
- o cabeçalho `AAAA/MM/DD hh:mm:ss <ms> <hex> [INFO|DEBUG Client <pid>]`.
Visto no Client.txt real desta máquina, com o cliente em português (2025-04 a 2026-06) e em inglês (2026-06 a
2026-11). Nos trechos em português que já têm a linha de loading (junho de 2026), as 242 áreas geradas tiveram
o `[LOADING SCREEN]` com o nome traduzido igual ao da cena (em inglês, 8051 de 8058). O Exile UI, que tem
pacotes de idioma, também procura "Generating level" fixo.

Muda com o idioma: a mensagem de sistema da morte do personagem (`PlayerSlain` da tabela BackendErrors do
jogo, "{0} has been slain.") e do suicídio (`PlayerSuicide`, "{0} has committed suicide.", morte por dano
próprio). Fonte: BackendErrors do PoE 2 nos dez idiomas do cliente (dump público LocalIdentity/poe2-data,
jan/2025) mais o Client.txt real. O português mudou depois do dump: "{0} foi morto." (no log real até
jan/2026) passou a "{0} morreu." (desde maio/2026). As duas ficam. Os outros idiomas vêm do dump, ainda sem
confirmação num log real.
"""

import re

# Idioma do cliente → frases de morte ("{0}" é o nome do personagem). Para pôr um idioma ou uma frase nova,
# copie o trecho fixo da linha ": <nome> ..." de um Client.txt real.
DEATH_PHRASES: dict[str, tuple[str, ...]] = {
    "English": ("{0} has been slain.", "{0} has committed suicide."),
    "Portuguese": ("{0} morreu.", "{0} foi morto.", "{0} cometeu suicídio."),
    "French": ("{0} vient de mourir.", "{0} a mis fin à ses jours."),
    "German": ("{0} wurde getötet.", "{0} hat Selbstmord begangen."),
    "Spanish": ("{0} ha muerto.", "{0} se ha suicidado."),
    "Russian": ("{0} был повержен.", "{0} покончил с собой"),
    "Thai": ("{0} ถูกสังหาร", "{0} ได้ฆ่าตัวตาย"),
    "Japanese": ("{0}が死亡しました。", "{0}が自殺しました。"),
    "Korean": ("{0} 님이 사망했습니다.", "{0} 님이 스스로 목숨을 끊었습니다."),
    "Traditional Chinese": ("{0} 被殺死了。", "{0} 自殺了。"),
}

_NAME = r"(?P<name>[^\s:]+?)"  # nome de personagem: sem espaço nem dois-pontos (pode ser de qualquer alfabeto)


def _pattern(phrase: str) -> re.Pattern:
    """Frase → regex da mensagem inteira (`: <frase com o nome>`). O espaço entre o nome e o resto e a
    pontuação final são opcionais: o dump não tem ponto em tailandês nem no suicídio em russo."""
    head, tail = phrase.split("{0}")
    tail = tail.rstrip(".。")
    gap = r"\s?" if tail.startswith(" ") else ""
    return re.compile(": " + re.escape(head) + _NAME + gap + re.escape(tail.lstrip()) + r"[.。]?")


_DEATHS = tuple(_pattern(phrase) for phrases in DEATH_PHRASES.values() for phrase in phrases)


def death_name(message: str) -> str | None:
    """Nome do personagem se `message` (o texto depois do cabeçalho) é a morte ou o suicídio dele, em
    qualquer idioma; None em qualquer outra linha (chat, fala de NPC, `/deaths`, nível, entrada na área)."""
    if not message.startswith(": "):
        return None
    for pattern in _DEATHS:
        found = pattern.fullmatch(message)
        if found is not None:
            return found["name"]
    return None
