"""Relatório de problema local (W4) e retenção/exclusão dos dados de diagnóstico (L12)."""

from datetime import UTC, datetime, timedelta, timezone
import json
import zipfile

import pytest

from truediv import retention, support_bundle
from truediv.quality_store import QualityStore
from truediv.runs import Run
from truediv.sessions import SessionStore
from truediv.store import RunStore

NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
LOCAL = timezone(timedelta(hours=-3))


def capture(folder, at, seed, ext="png"):
    path = folder / f"{at:%Y%m%dT%H%M%S}_{at:%f}Z_{seed}.{ext}"
    path.write_bytes(b"x" * 10)
    return path


# Relatório
def test_mask_hides_user_paths_and_secret_values():
    text = 'Z:\\Users\\sample-user\\truediv\\data token=abc123 "install_id": "u-1" Z:/Users/sample-user/x'
    masked = support_bundle.mask(text)
    assert "sample-user" not in masked and "abc123" not in masked and "u-1" not in masked
    assert "Z:\\Users\\<user>" in masked and "token=<oculto>" in masked


USERS = ["sample-user", "Perfil Sintético", "Perfil De Teste", "teste.exemplo", "d'Exemplo", "D'Índice Duplo", "fulano (2)", "Ação  Dupla"]


@pytest.mark.parametrize("user", USERS)
@pytest.mark.parametrize("slash", ["\\", "\\\\", "/"])
@pytest.mark.parametrize("tail", ["{s}AppData{s}Roaming{s}TrueDiv{s}x.png", "{s}", "", "{s}AppData{s}x.py\", line 10, in x"])
@pytest.mark.parametrize("quote", ["", "'", '"'])
def test_name_of_the_windows_user_is_masked_whole(user, slash, tail, quote):
    """Nome com espaço ou apóstrofo: só a primeira palavra era mascarada, e o sobrenome ia no relatório."""
    path = f"Z:{slash}Users{slash}{user}{tail.format(s=slash)}"
    masked = support_bundle.mask(f"antes {quote}{path}{quote}\ndepois")
    assert not any(part in masked for part in user.replace("'", " ").replace("(", " ").replace(")", " ").split() if len(part) > 1)
    assert masked.startswith(f"antes {quote}Z:{slash}Users{slash}<user>") and masked.endswith("\ndepois")  # as outras linhas ficam
    if tail.startswith("{s}AppData"):
        assert "AppData" in masked and ("x.png" in masked or "x.py" in masked)  # o resto do caminho continua útil


def test_mask_of_one_path_does_not_hide_the_next_one_nor_the_rest_of_a_json():
    text = 'Z:\\Users\\Perfil Um\\a.py e D:\\Users\\Perfil Dois\\b.py {"path": "Z:/Users/Perfil Um", "reason": "no_focus"}'
    masked = support_bundle.mask(text)
    assert masked == 'Z:\\Users\\<user>\\a.py e D:\\Users\\<user>\\b.py {"path": "Z:/Users/<user>", "reason": "no_focus"}'


def test_bundle_has_only_the_allowlisted_files(tmp_path):
    log = tmp_path / "truediv.log"
    log.write_text("linha Z:\\Users\\sample-user\\a.png\n", encoding="utf-8")
    cap_log = tmp_path / "capture_log.jsonl"
    old = {"at": (NOW - timedelta(days=5)).isoformat(), "trigger": "return"}
    new = {"at": (NOW - timedelta(hours=1)).isoformat(), "trigger": "return", "reason": "no_focus"}
    cap_log.write_text(json.dumps(old) + "\n" + json.dumps(new) + "\nlixo\n", encoding="utf-8")
    crop = tmp_path / "1_0_0.png"
    crop.write_bytes(b"\x89PNG")
    files = support_bundle.build({"app": "0.1.0"}, log, cap_log, [crop, tmp_path / "sumiu.png"], NOW)
    assert set(files) == {"info.json", "capture_log.jsonl", "truediv.log", "recortes/celula_01.png"}
    assert files["capture_log.jsonl"].decode().count("\n") == 1  # só os 2 últimos dias
    assert b"sample-user" not in files["truediv.log"]
    rows = support_bundle.preview(files)
    assert [r["name"] for r in rows][-1] == "recortes/ (1)"
    target = tmp_path / "relatorio.zip"
    assert support_bundle.write(target, files) > 0
    assert sorted(zipfile.ZipFile(target).namelist()) == sorted(files)


def test_settings_in_the_bundle_come_from_the_allowlist():
    values = {"pause_hideout": "1", "install_id": "segredo", "label_upload": "on"}
    info = support_bundle.settings_info(values.get)
    assert "install_id" not in info and info["label_upload"] == "on"


# Retenção e exclusão
def seed_session(tmp_path):
    store = RunStore(tmp_path / "truediv.db")
    sessions = SessionStore(store)
    keep, gone = sessions.create("fica", NOW - timedelta(days=2)), sessions.create("sai", NOW - timedelta(hours=3))
    start = (NOW - timedelta(hours=2)).astimezone(LOCAL)
    run = Run(1, "MapPit", 22, start, start + timedelta(minutes=6))
    store.save(run, gone)
    other = Run(2, "MapIceCave", 33, start - timedelta(days=2), start - timedelta(days=2) + timedelta(minutes=5))
    store.save(other, keep)
    quality = QualityStore(store.db)
    crops = tmp_path / "unknown_cells"
    crops.mkdir()
    read = quality.add_read(start + timedelta(minutes=7), "volta", gone, {})
    image = crops / f"{read}_1_1.png"
    image.write_bytes(b"png")
    quality.add_unknowns(read, (start.isoformat(), 22), 1, [(1, 1, 1, str(image))])
    captures = tmp_path / "live"
    captures.mkdir()
    mine = capture(captures, (start + timedelta(minutes=6, seconds=5)).astimezone(UTC), 22)
    other_seed = capture(captures, (start + timedelta(minutes=6)).astimezone(UTC), 99)
    other_map = capture(captures, (other.started_at + timedelta(minutes=5)).astimezone(UTC), 33)
    (captures / "nao_e_captura.png").write_bytes(b"x")
    from truediv.notices import NoticeDesk
    NoticeDesk(store.db).observe({"phase": "failed", "reason": "no_focus", "at": NOW.isoformat()}, (start.isoformat(), 22), gone)
    return store, sessions, gone, crops, captures, image, mine, other_seed, other_map


def test_deleting_a_session_removes_its_reads_crops_and_captures_only(tmp_path):
    store, sessions, gone, crops, captures, image, mine, other_seed, other_map = seed_session(tmp_path)
    assert retention.forget_preview(store.db, gone, crops, captures) == {
        "runs": 1, "maps": 1, "crops": 1, "captures": 1, "protected": False}
    result = retention.forget_session(store.db, gone, crops, captures)
    assert result == {"runs": 1, "crops": 1, "captures": 1, "failed": 0}
    assert store.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1  # a run da outra sessão fica
    assert gone not in [s["id"] for s in sessions.list()]
    assert not image.exists() and not mine.exists()
    assert other_seed.exists() and other_map.exists() and (captures / "nao_e_captura.png").exists()
    assert store.db.execute("SELECT COUNT(*) FROM unknown_cells").fetchone()[0] == 0
    assert store.db.execute("SELECT COUNT(*) FROM inventory_reads").fetchone()[0] == 0
    assert store.db.execute("SELECT COUNT(*) FROM notices WHERE session_id = ?", (gone,)).fetchone()[0] == 0


def test_retention_keeps_everything_by_default_and_prunes_by_age(tmp_path):
    folder = tmp_path / "live"
    folder.mkdir()
    old = capture(folder, NOW - timedelta(days=20), 1)
    fresh = capture(folder, NOW - timedelta(days=2), 1, "json")
    assert retention.prune_captures(folder, 0, NOW) == 0 and old.exists()
    assert retention.prune_captures(folder, 14, NOW) == 1 and not old.exists() and fresh.exists()
    assert retention.usage(folder, tmp_path / "nada") == {"captures": 1, "capture_sets": 1, "capture_bytes": 10, "crops": 0,
                                                          "crop_bytes": 0}
    assert retention.clear_captures(folder) == 1


def test_mask_covers_bearer_headers_and_query_strings():
    masked = support_bundle.mask("Authorization: Bearer abc123 xyz\nGET /x?token=s3cr3t&page=2 https://h/?key=k1")
    assert "abc123" not in masked and "xyz" not in masked and "s3cr3t" not in masked and "k1" not in masked
    assert "page=2" in masked and "Authorization: <oculto>" in masked


def test_capture_of_the_next_session_on_the_same_map_is_not_taken(tmp_path):
    """Sessão nova no mesmo mapa (mesmo seed): a captura da run seguinte fica com ela."""
    store, sessions, gone, crops, captures, image, mine, other_seed, other_map = seed_session(tmp_path)
    end = datetime.fromisoformat(store.db.execute("SELECT ended_at FROM runs WHERE session_id = ?", (gone,)).fetchone()[0])
    newer = sessions.create("nova", end.astimezone(UTC))
    run = Run(3, "MapPit", 22, end + timedelta(minutes=2), end + timedelta(minutes=4))
    store.save(run, newer)
    next_capture = capture(captures, (end + timedelta(minutes=4, seconds=5)).astimezone(UTC), 22)
    assert retention.forget_preview(store.db, gone, crops, captures)["captures"] == 1
    retention.forget_session(store.db, gone, crops, captures)
    assert not mine.exists() and next_capture.exists()


def test_failure_in_the_middle_changes_nothing(tmp_path):
    store, sessions, gone, crops, captures, image, mine, other_seed, other_map = seed_session(tmp_path)
    before = {t: store.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("runs", "sessions", "inventory_reads", "unknown_cells", "notices")}
    store.db.execute("CREATE TRIGGER falha BEFORE DELETE ON runs BEGIN SELECT RAISE(ABORT, 'falha forçada'); END")
    store.db.commit()
    import sqlite3
    try:
        retention.forget_session(store.db, gone, crops, captures)
    except sqlite3.DatabaseError:
        pass
    else:
        raise AssertionError("a falha forçada não chegou")
    after = {t: store.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in before}
    assert after == before and image.exists() and mine.exists()


def test_report_shows_every_allowed_setting_the_player_chose(tmp_path):
    """F12: a chave errada (`session_open_mode`) deixava a configuração de abertura sempre vazia. As escolhas passam
    pelos comandos de verdade: um nome de configuração que mude sem mudar aqui aparece como vazio."""
    from test_late_read import open_engine

    engine = open_engine(tmp_path)
    engine.league.set_available([{"id": "Liga de Teste", "name": "Liga de Teste", "fetched_at": None}], None)
    unprotect = retention.captures_mark([], "unprotect", 7, True)  # desligar a proteção pede a marca da confirmação
    for command in ({"cmd": "set_pause_hideout", "on": True}, {"cmd": "session_open_mode", "value": "new"},
                    {"cmd": "session_open_recent", "value": 15}, {"cmd": "data_retention_set", "days": 7},
                    {"cmd": "capture_protect_set", "on": False, "confirm": True, "mark": unprotect}, {"cmd": "label_upload_set", "on": True},
                    {"cmd": "price_source", "value": "community"},
                    {"cmd": "inventory_key_set", "key": "K", "confirmed": True},
                    {"cmd": "league_set", "league": "Liga de Teste"}):
        engine.commands.put(command)
    engine._handle_commands()
    shown = engine._support_info()["settings"]
    expected = {"pause_hideout": "1", "session_on_open": "new", "session_open_recent_min": "15", "capture_retention_days": "7",
                "capture_protect": "0", "label_upload": "on", "inventory_key": "K", "league": "Liga de Teste",
                "league_chosen_by": "player"}
    assert {key: shown.get(key) for key in expected} == expected
    assert set(shown) == {*expected, "price_source"}  # nada além da lista
    engine.store.close()


@pytest.mark.parametrize("mode", ["ask", "new", "continue"])
def test_exported_report_shows_the_saved_session_open_mode(tmp_path, monkeypatch, mode, package_version):
    from test_late_read import open_engine

    engine = open_engine(tmp_path)
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "relatorio.zip"
    try:
        engine.commands.put({"cmd": "session_open_mode", "value": mode})
        engine.commands.put({"cmd": "support_bundle", "path": str(target)})
        engine._handle_commands()
        with zipfile.ZipFile(target) as bundle:
            info = json.loads(bundle.read("info.json"))
            assert info["settings"].get("session_on_open") == mode
            assert info["app"] == package_version
    finally:
        engine.store.close()


def test_report_never_carries_what_identifies_the_installation(tmp_path):
    from test_late_read import open_engine
    from truediv.community import install_id

    engine = open_engine(tmp_path)
    secret = install_id(engine.store)
    assert secret not in json.dumps(engine._support_info())
    engine.store.close()
