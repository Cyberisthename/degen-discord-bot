import pytest

from lannerbot.db import DB, START_COINS


def test_new_user_gets_starting_coins():
    db = DB()
    assert db.balance(1, 2) == START_COINS


def test_debit_credit_never_negative():
    db = DB()
    assert db.debit(1, 1, 200) and db.balance(1, 1) == START_COINS - 200
    assert not db.debit(1, 1, 10_000) and db.balance(1, 1) == START_COINS - 200
    assert db.credit(1, 1, 50) == START_COINS - 150
    with pytest.raises(ValueError):
        db.credit(1, 1, -5)
    with pytest.raises(ValueError):
        db.debit(1, 1, -5)


def test_transfer():
    db = DB()
    assert db.transfer(1, 1, 2, 100)
    assert db.balance(1, 1) == START_COINS - 100 and db.balance(1, 2) == START_COINS + 100
    assert not db.transfer(1, 1, 2, 10**9)
    assert not db.transfer(1, 1, 2, 0)
    assert db.balance(1, 1) + db.balance(1, 2) == 2 * START_COINS


def test_guilds_are_separate():
    db = DB()
    db.credit(1, 5, 1000)
    assert db.balance(2, 5) == START_COINS


def test_cooldowns_settings_kv_top():
    db = DB()
    assert db.cd_remaining(1, 1, "x", 100) == 0
    db.cd_set(1, 1, "x")
    assert 99 < db.cd_remaining(1, 1, "x", 100) <= 100
    db.cd_set(1, 1, "y", ts=0)
    assert db.cd_remaining(1, 1, "y", 100) == 0
    assert db.get_setting(1, "a", "d") == "d"
    db.set_setting(1, "a", 5)
    assert db.get_setting(1, "a") == "5"
    db.kv_set("k", 1); assert db.kv_get("k") == "1"
    db.credit(1, 10, 5000); db.credit(1, 11, 100)
    assert db.top(1, "coins", 2)[0]["user_id"] == 10
    db.set_fields(1, 10, xp=300, level=2)
    assert db.rank_of(1, 10) == 1 and db.rank_of(1, 11) == 2
    db.record_result(1, 10, 50); db.record_result(1, 10, -20)
    r = db.user(1, 10); assert r["won"] == 50 and r["lost"] == 20
