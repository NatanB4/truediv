"""Client.txt em cada idioma do cliente do PoE 2: a morte vem traduzida, o resto é fixo em inglês.

Linhas sintéticas no formato do jogo, com nomes de personagem e de área inventados em cada alfabeto.
"""

from datetime import datetime, timedelta

import pytest

from truediv.log_phrases import DEATH_PHRASES, death_name
from truediv.log_watcher import AreaGenerated, AreaLoaded, AreaWatcher, ClientTail, Death
from truediv.runs import RunTracker, Stack

NAMES = {"English": "Exile_One", "Portuguese": "Exilada", "French": "Exilé", "German": "Verbannte",
         "Spanish": "Exiliado", "Russian": "Изгнанник", "Thai": "ผู้ถูกเนรเทศ", "Japanese": "追放者",
         "Korean": "유배자", "Traditional Chinese": "流亡者"}
# Nomes de área traduzidos (inventados) para a cena e o loading da mesma área, como o cliente grava.
SCENES = {"English": ("Old Pit", "Quiet Hideout"), "Portuguese": ("Fosso Antigo (Abismo)", "Refúgio Calmo"),
          "Russian": ("Старая яма", "Тихое убежище"), "Thai": ("หลุมเก่า", "ที่หลบภัยเงียบ"),
          "Japanese": ("古い穴", "静かな隠れ家"), "Korean": ("오래된 구덩이", "조용한 은신처"),
          "Traditional Chinese": ("舊坑（深處）", "安靜藏身處")}
START = datetime(2026, 11, 28, 10, 0).astimezone()


def _line(seconds, text, level="INFO"):
    return f"{START + timedelta(seconds=seconds):%Y/%m/%d %H:%M:%S} 1000 abc [{level} Client 4242] {text}"  # hora local


CASES = [(language, phrase) for language, phrases in DEATH_PHRASES.items() for phrase in phrases]


@pytest.mark.parametrize("language,phrase", CASES, ids=[f"{lang}-{i}" for i, (lang, _) in enumerate(CASES)])
def test_death_and_suicide_in_every_client_language(language, phrase):
    name = NAMES[language]
    event = AreaWatcher().feed(_line(0, ": " + phrase.format(name)))
    assert isinstance(event, Death) and event.name == name


@pytest.mark.parametrize("message,name", [
    (": Exilada morreu.", "Exilada"),  # português desde 2026
    (": Exilada foi morto.", "Exilada"),  # português até 2026
    (": 유배자님이 사망했습니다.", "유배자"),  # coreano sem o espaço antes de "님이"
    (": ผู้ถูกเนรเทศ ถูกสังหาร.", "ผู้ถูกเนรเทศ"),  # tailandês com ponto final
    (": Изгнанник покончил с собой.", "Изгнанник"),
])
def test_small_variations_of_the_phrases_still_count(message, name):
    assert death_name(message) == name


@pytest.mark.parametrize("message", [
    "#Exilada: morreu.",  # chat: o texto do jogador nunca começa com ": "
    "#Exilada: o boss morreu e nao abriu",
    "Jacob, o Anunciador: O imediato morreu!",  # fala de NPC
    ": Você morreu 331 vezes.",  # resposta do /deaths
    ": Você nunca morreu.",
    ": Exilada entrou na área.",
    ": Exilada (Monge) chegou ao nível 12",
    ": Exile_One has joined the area.",
    ": Exile_One (Monk) is now level 12",
    "@From Exile_One: you have been slain.",
    "[SCENE] Set Source [Exilada morreu.]",
])
def test_other_lines_are_not_deaths(message):
    assert death_name(message) is None


def _area(seconds, area, seed, scene, level=80):
    return [_line(seconds, f'Generating level {level} area "{area}" with seed {seed}', "DEBUG"),
            _line(seconds, f"[SCENE] Set Source [{scene}]"),
            _line(seconds + 2, f"[LOADING SCREEN] ({scene}) Duration = 2.5 seconds")]


@pytest.mark.parametrize("language", sorted(SCENES))
def test_area_lines_are_fixed_and_scene_names_follow_the_client_language(language, tmp_path):
    """Com nomes de área traduzidos (iguais na cena e no loading), o mapa, a morte e a volta ao Hideout
    chegam ao tracker; a captura da volta dispara com o seed do mapa."""
    pit, hideout = SCENES[language]
    log = tmp_path / "Client.txt"
    log.write_text("\n".join(_area(-60, "HideoutSummit", 1, hideout, 65)) + "\n", encoding="utf-8")
    tail, tracker = ClientTail(log), RunTracker()
    tracker.snapshot({"chaos": Stack(10, 0.1)}, START)
    lines = (_area(0, "MapPit", 7, pit) + [_line(30, ": " + DEATH_PHRASES[language][0].format("X_1"))]
             + _area(31, "MapPit", 7, pit) + _area(120, "HideoutSummit", 1, hideout, 65))
    with log.open("a", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
    arrival = tail.poll()
    events = tail.drain()
    for event in events:
        tracker.feed(event)
    assert [type(e) for e in events] == [AreaGenerated, AreaLoaded, Death, AreaGenerated, AreaLoaded,
                                         AreaGenerated, AreaLoaded]
    assert arrival is not None and (arrival.map_area, arrival.map_seed) == ("MapPit", 7)
    run = tracker.runs[0]
    assert (run.entries, run.deaths, run.death_seconds) == (1, 1, 2.5)  # renasceu no mapa: o loading conta
