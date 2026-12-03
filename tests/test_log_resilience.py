"""L3: Client.txt rotacionado, apagado ou inacessível não derruba o tail nem perde a transição em andamento."""

import os

from truediv.log_watcher import REPLAY_MAX_BYTES, AreaGenerated, AreaLoaded, ClientTail, HideoutArrival

PREFIX = "2026/11/23 05:08:09 123794375 2caa22f9 [DEBUG Client 34116] "
MAP = [
    'Generating level 79 area "MapPit" with seed 240446755',
    "[SCENE] Set Source [Pit]",
    "[LOADING SCREEN] (Pit) Duration = 9.65118 seconds",
]
HIDEOUT = [
    'Generating level 65 area "HideoutRemidusMonastery_" with seed 1',
    "[SCENE] Set Source [Saints End Monastery Hideout]",
    "[LOADING SCREEN] (Saints End Monastery Hideout) Duration = 2.50205 seconds",
]
ARRIVAL = HideoutArrival(34116, "MapPit", 240446755)


def _lines(*lines):
    return "".join(f"{PREFIX}{line}\n" for line in lines)


def _append(path, *lines):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(_lines(*lines))


def test_missing_log_at_start_waits_and_then_reads(tmp_path):
    path = tmp_path / "Client.txt"
    tail = ClientTail(path)  # o jogo ainda não criou o log: não é exceção
    assert tail.status == "missing" and tail.poll() is None
    _append(path, *MAP)
    assert tail.poll() is None and tail.status == "reading"
    assert tail.drain() == []  # a abertura só reconstrói o estado
    _append(path, *HIDEOUT)
    assert tail.poll() == ARRIVAL


def test_truncated_log_keeps_transition_in_progress(tmp_path):
    path = tmp_path / "Client.txt"
    _append(path, *(["[SCENE] Set Source [x]"] * 50), *MAP)
    tail = ClientTail(path)
    _append(path, HIDEOUT[0])  # saiu do mapa
    assert tail.poll() is None
    path.write_text(_lines(*HIDEOUT[1:]), encoding="utf-8")  # truncado no lugar, menor que antes
    assert tail.poll() == ARRIVAL  # a volta ao Hideout não se perdeu
    assert [type(e) for e in tail.drain()] == [AreaGenerated, AreaLoaded]


def test_deleted_and_recreated_log_keeps_transition(tmp_path):
    path = tmp_path / "Client.txt"
    _append(path, *MAP, HIDEOUT[0])
    tail = ClientTail(path)
    path.unlink()
    assert tail.poll() is None and tail.status == "missing"  # apagado: espera, sem derrubar
    _append(path, *HIDEOUT[1:])  # recriado
    assert tail.poll() == ARRIVAL and tail.status == "reading"


def test_recreated_log_that_grew_past_old_offset_is_detected(tmp_path):
    """Truncado e regravado maior que o offset antigo (mesmo arquivo): o começo diferente denuncia."""
    path = tmp_path / "Client.txt"
    _append(path, *MAP, HIDEOUT[0])
    tail = ClientTail(path)
    other = "2026/11/23 06:00:00 1 2caa22f9 [DEBUG Client 34116] "
    with path.open("r+", encoding="utf-8") as stream:
        stream.truncate(0)
        stream.write("".join(f"{other}[SCENE] Set Source [y]\n" for _ in range(20)))
        stream.write(_lines(*HIDEOUT[1:]))
    assert tail.poll() == ARRIVAL


def test_arrival_survives_temporary_read_error(tmp_path, monkeypatch):
    path = tmp_path / "Client.txt"
    _append(path, *MAP)
    tail = ClientTail(path)
    _append(path, *HIDEOUT)
    arrival = tail.poll()
    assert arrival == ARRIVAL

    def denied(*_args, **_kwargs):
        raise PermissionError("bloqueado pelo antivírus")

    monkeypatch.setattr(type(path), "open", denied)
    assert tail.poll() is arrival  # a captura em andamento não acha que saiu do Hideout
    assert tail.status == "denied"
    monkeypatch.undo()
    assert tail.poll() is arrival and tail.status == "reading"


def test_large_recreated_log_only_rebuilds_state(tmp_path):
    """Arquivo trocado por outro grande (histórico antigo): reconstrói o estado sem gerar eventos velhos."""
    path = tmp_path / "Client.txt"
    _append(path, *MAP)
    tail = ClientTail(path)
    big = path.with_name("old.txt")
    filler = _lines(*(["[SCENE] Set Source [z]"] * (REPLAY_MAX_BYTES // 60 + 10)))
    big.write_text(filler + _lines(*MAP, *HIDEOUT), encoding="utf-8")
    os.replace(big, path)
    assert tail.poll() is None and tail.drain() == []
    _append(path, *MAP, *HIDEOUT)
    assert tail.poll() == ARRIVAL
