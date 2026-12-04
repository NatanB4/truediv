"""Contract for the transaction used to switch sessions."""

from contextlib import closing
import sqlite3

import pytest

from truediv.store import RunStore


def test_exception_rolls_back_writes_and_discards_after_commit(tmp_path):
    with closing(RunStore(tmp_path / "truediv.db")) as store:
        callbacks = []
        with pytest.raises(ValueError, match="falha sintética"), store.transaction():
            store.set_setting("test", "incompleto")
            store.after_commit(lambda: callbacks.append("desfeito"))
            raise ValueError("falha sintética")

        assert store.setting("test") is None and not store.db.in_transaction
        with store.transaction():
            store.after_commit(lambda: callbacks.append("confirmado"))
        assert callbacks == ["confirmado"]


def test_nested_transaction_is_rejected_without_interrupting_the_outer_transaction(tmp_path):
    with closing(RunStore(tmp_path / "truediv.db")) as store:
        with store.transaction():
            store.set_setting("test", "externa")
            with pytest.raises(RuntimeError, match="transação"), store.transaction():
                pytest.fail("a transação interna não deve começar")
            assert store.db.in_transaction
        assert store.setting("test") == "externa"


def test_commit_inside_transaction_waits_for_the_outer_commit(tmp_path):
    path = tmp_path / "truediv.db"
    with closing(RunStore(path)) as store, closing(sqlite3.connect(path)) as observer:
        callbacks = []
        with store.transaction():
            store.set_setting("test", "confirmado")
            store.after_commit(lambda: callbacks.append("confirmado"))
            store.commit()
            assert observer.execute("SELECT value FROM settings WHERE key = 'test'").fetchone() is None
            assert callbacks == []

        assert observer.execute("SELECT value FROM settings WHERE key = 'test'").fetchone() == ("confirmado",)
        assert callbacks == ["confirmado"]
