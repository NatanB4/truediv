"""PoE 2 Client.txt phrases that vary by client language and phrases that stay fixed.

Fixed in English in every language (game engine lines, independent of UI text):
- `Generating level N area "<id>" with seed S`: the area ID is internal (Map..., Hideout..., Abyss_...).
- `[SCENE] Set Source [<area name>]` and `[LOADING SCREEN] (<area name>) Duration = N seconds`: only the area name
  is translated, and it matches across both lines for the same area. The number uses a decimal point even in Portuguese.
- The header `YYYY/MM/DD hh:mm:ss <ms> <hex> [INFO|DEBUG Client <pid>]`.
Observed in this machine's real Client.txt with a Portuguese client (2025-04 to 2026-06) and an English client (2026-06 to
2026-11). In the Portuguese sections that already have loading lines (June 2026), all 242 generated areas had
a `[LOADING SCREEN]` name that matched the translated scene name (8051 of 8058 in English). Exile UI, which ships
language packs, also looks for the fixed "Generating level" text.

Varies by language: system messages for character death (the game BackendErrors table's `PlayerSlain`,
"{0} has been slain.") and suicide (`PlayerSuicide`, "{0} has committed suicide.", death by self-inflicted
damage). Source: PoE 2 BackendErrors in all ten client languages (public LocalIdentity/poe2-data dump,
Jan/2025), plus real Client.txt logs. Portuguese changed after the dump: "{0} foi morto." (in real logs through
Jan/2026) became "{0} morreu." (since May/2026). Keep both. The other languages are from the dump and have not yet
been verified against a real log.
"""

import re

# Client language → death phrases ("{0}" is the character name). To add a language or phrase,
# copy the fixed part from the ": <character name> ..." line in a real Client.txt.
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

_NAME = r"(?P<name>[^\s:]+?)"  # Character name: no spaces or colons (can use any alphabet).


def _pattern(phrase: str) -> re.Pattern:
    """Phrase → regex for the entire message (`: <phrase with the character name>`). The space after the name and the
    final punctuation are optional. The dump has no period in Thai or in the Russian suicide phrase."""
    head, tail = phrase.split("{0}")
    tail = tail.rstrip(".。")
    gap = r"\s?" if tail.startswith(" ") else ""
    return re.compile(": " + re.escape(head) + _NAME + gap + re.escape(tail.lstrip()) + r"[.。]?")


_DEATHS = tuple(_pattern(phrase) for phrases in DEATH_PHRASES.values() for phrase in phrases)
_LOGIN = re.compile(r"Connecting to login server at (?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\]):[0-9]{1,5}")


def login_connecting(message: str) -> bool:
    """Matches the engine's login connection line, excluding game-server connections and player chat."""
    return message.startswith("Connecting to login server at ") and _LOGIN.fullmatch(message) is not None


def death_name(message: str) -> str | None:
    """The character's name if `message` (text after the header) is their death or suicide, in
    any language. None for other lines (chat, NPC dialogue, `/deaths`, level, or area entry)."""
    if not message.startswith(": "):
        return None
    for pattern in _DEATHS:
        found = pattern.fullmatch(message)
        if found is not None:
            return found["name"]
    return None
