"""Pure logic + DB + memory tests for the Degen feature pack."""
import random
import time

import pytest

from lannerbot import games, memory
from lannerbot.db import DB, START_COINS


# ---------------------------------------------------------------- games (pure)
def test_house_always_has_an_edge():
    for risk in games.PLINKO:
        assert 0.9 < games.plinko_rtp(risk) < 1.0
    assert 0.85 < games.scratch_rtp() < 1.0
    for i in range(len(games.HORSES)):  # sum of 1/odds must exceed... edge: p*odds < 1
        p = games.HORSES[i][2] / sum(h[2] for h in games.HORSES)
        assert p * games.horse_odds(i) < 1


def test_mines_multiplier_grows_and_has_edge():
    prev = 1.0
    for k in range(1, 8):
        m = games.mines_multiplier(20, 3, k)
        assert m > prev
        prev = m
    assert games.mines_multiplier(20, 3, 0) == 1.0
    # fair value for 1 pick with 3/20 mines = 20/17; edge shaves 3%
    assert games.mines_multiplier(20, 3, 1) == pytest.approx(20 / 17 * 0.97, abs=0.01)
    assert len(games.mines_board(20, 5)) == 5


def test_hilo_probabilities():
    assert games.hilo_prob(14, "higher") == 0 and games.hilo_step_mult(14, "higher") == 0
    assert games.hilo_prob(2, "lower") == 0
    assert games.hilo_prob(8, "higher") == pytest.approx(6 / 13)
    assert games.hilo_correct(5, 9, "higher") and not games.hilo_correct(5, 5, "higher")
    assert games.hilo_correct(5, 3, "lower")


def test_russian_roulette_multiplier():
    assert games.rr_multiplier(0) == 1.0
    assert games.rr_multiplier(1) == pytest.approx(6 / 5 * 0.97, abs=0.01)
    assert games.rr_multiplier(5) > games.rr_multiplier(4)


def test_tictactoe_winner():
    assert games.ttt_winner(["X", "X", "X"] + [None] * 6) == "X"
    assert games.ttt_winner([None] * 3 + ["O", "O", "O"] + [None] * 3) == "O"
    assert games.ttt_winner(["X", None, None, None, "X", None, None, None, "X"]) == "X"
    assert games.ttt_winner(["X", "O", "X", "X", "O", "O", "O", "X", "X"]) == "draw"
    assert games.ttt_winner([None] * 9) is None


def test_rps_winner():
    assert games.rps_winner("rock", "scissors") == 1
    assert games.rps_winner("rock", "paper") == 2
    assert games.rps_winner("paper", "paper") == 0
    assert games.rps_winner("scissors", "paper") == 1


def test_wordle_score_handles_duplicates():
    assert games.wordle_score("crane", "crane") == list("ggggg")
    assert games.wordle_score("speed", "abide") == ["b", "b", "y", "b", "y"]
    assert games.wordle_score("llama", "hello") == ["y", "y", "b", "b", "b"]
    assert all(len(w) == 5 for w in games.WORDLE_WORDS) and len(games.WORDLE_WORDS) > 300


def test_horse_race_winner_crosses_first():
    rng = random.Random(1)
    for _ in range(50):
        winner, frames = games.horse_race(rng)
        last = frames[-1]
        assert last[winner] == games.TRACK
        assert all(p < games.TRACK for i, p in enumerate(last) if i != winner)
        for a, b in zip(frames, frames[1:]):
            assert all(y >= x for x, y in zip(a, b))  # nobody moves backwards


def test_parse_duration():
    assert games.parse_duration("10m") == 600
    assert games.parse_duration("1h30m") == 5400
    assert games.parse_duration("2d") == 172800
    assert games.parse_duration("15") == 900
    assert games.parse_duration("soon") is None and games.parse_duration("") is None and games.parse_duration("0m") is None


def test_market_price_walk_stays_sane():
    rng = random.Random(3)
    for sym, (_, base, vol) in games.SYMBOLS.items():
        p = base
        for _ in range(2000):
            p = games.step_price(p, base, vol, rng)
            assert 1.0 <= p <= base * 20
    assert games.buy_cost(100, 10) > 1000 > games.sell_value(100, 10)


def test_heist_and_lottery_helpers():
    assert games.heist_chance(2) < games.heist_chance(5) <= 0.75
    assert games.heist_chance(100) == 0.75
    assert games.lottery_pick({}) == (None, 0)
    w, total = games.lottery_pick({7: 1, 8: 3}, random.Random(0))
    assert w in (7, 8) and total == 4
    wins = sum(games.lottery_pick({1: 1, 2: 9}, random.Random(i))[0] == 2 for i in range(400))
    assert wins > 300  # weighted by tickets


def test_crime_and_loot_distributions():
    rng = random.Random(5)
    kinds = [games.crime_outcome(rng)[0] for _ in range(2000)]
    assert 0.5 < kinds.count("win") / 2000 < 0.6 and "jail" in kinds and "fine" in kinds
    boosted = [games.crime_outcome(random.Random(i), 0.15)[0] for i in range(2000)]
    assert boosted.count("win") > kinds.count("win")
    rolls = [games.lootbox_roll(random.Random(i)) for i in range(2000)]
    avg = sum(v for k, v in rolls if k == "coins") / 2000
    assert 200 < avg < 500 and any(k == "item" for k, _ in rolls)
    assert games.item_key("Lucky Charm") == "charm" and games.item_key("nope") is None


def test_achievements_and_pet_levels():
    snap = dict(coins=20000, level=1, streak=0, won=1, bigwin=0, bigloss=0, games=1, crimes=0, jails=0, heists_won=0,
                bounties=0, wordles=0, married=False, pet=False, shares=0)
    got = games.new_achievements(snap, set())
    assert "first_blood" in got and "rich" in got and "millionaire" not in got
    assert "first_blood" not in games.new_achievements(snap, {"first_blood"})
    assert games.pet_level(0) == 1 and games.pet_level(5000) > games.pet_level(300) > 1
    assert games.pet_work_bonus(5, True) == 0 and games.pet_work_bonus(100, False) == 0.30


# ---------------------------------------------------------------- db
def test_stats_inventory_and_record_result():
    db = DB()
    db.record_result(1, 1, 500)
    db.record_result(1, 1, -900)
    db.record_result(1, 1, 0)
    assert db.stat_get(1, 1, "bigwin") == 500 and db.stat_get(1, 1, "bigloss") == 900 and db.stat_get(1, 1, "games") == 3
    db.stat_add(1, 1, "crimes", 2); db.stat_add(1, 1, "crimes")
    assert db.stat_get(1, 1, "crimes") == 3
    assert db.top_stat(1, "bigloss")[0]["user_id"] == 1
    db.inv_add(1, 1, "shield", 2)
    assert db.inv_take(1, 1, "shield") and db.inv_qty(1, 1, "shield") == 1
    assert not db.inv_take(1, 1, "shield", 5) and db.inv_qty(1, 1, "shield") == 1
    assert db.inv_all(1, 1) == {"shield": 1}


def test_pets_marriage_bounties():
    db = DB()
    db.pet_create(1, 1, "cat", "Tom")
    db.pet_update(1, 1, xp=50)
    assert db.pet_get(1, 1)["xp"] == 50 and db.pet_get(1, 2) is None
    assert db.marry(1, 1, 2) and db.spouse_of(1, 1) == 2 and db.spouse_of(1, 2) == 1
    assert not db.marry(1, 1, 3) and not db.marry(1, 3, 3)
    assert db.divorce(1, 2) and db.spouse_of(1, 1) is None
    db.bounty_add(1, 5, 1, 300); db.bounty_add(1, 5, 2, 200); db.bounty_add(1, 6, 1, 100)
    assert db.bounty_total(1, 5) == 500 and db.bounty_list(1)[0]["target"] == 5
    assert db.bounty_claim(1, 5) == 500 and db.bounty_total(1, 5) == 0


def test_market_lottery_giveaway_reminders_afk_ach():
    db = DB()
    db.market_set("DEGE", 120.5, 100)
    assert db.market_get()["DEGE"]["price"] == 120.5
    db.hold_set(1, 1, "DEGE", 3, 400)
    assert db.hold_get(1, 1, "DEGE") == (3, 400) and db.hold_all(1, 1) == {"DEGE": (3, 400)}
    db.lottery_add(1, 1, 2); db.lottery_add(1, 1, 3); db.lottery_add(1, 2, 1)
    assert db.lottery_tickets(1) == {1: 5, 2: 1}
    db.lottery_clear(1)
    assert db.lottery_tickets(1) == {}
    gid = db.giveaway_create(1, 10, 1, 500, "500 coins", 2, time.time() - 1)
    assert db.giveaway_enter(gid, 5) and not db.giveaway_enter(gid, 5)
    assert db.giveaway_entries(gid) == [5] and [r["id"] for r in db.giveaway_due(time.time())] == [gid]
    db.giveaway_done(gid)
    assert db.giveaway_due(time.time()) == []
    rid = db.remind_add(1, 10, 1, time.time() - 5, "hi")
    assert db.remind_pending_count(1) == 1 and db.remind_due(time.time())[0]["id"] == rid
    db.remind_done(rid)
    assert db.remind_pending_count(1) == 0
    db.afk_set(1, 1, "brb")
    assert db.afk_get(1, 1)["reason"] == "brb" and db.afk_clear(1, 1) and not db.afk_clear(1, 1)
    assert db.ach_grant(1, 1, "x") and not db.ach_grant(1, 1, "x") and db.ach_has(1, 1) == {"x"}


def test_streak_leaderboard_columns_allowed():
    db = DB()
    db.set_fields(1, 1, streak=9)
    assert db.top(1, "streak")[0]["streak"] == 9
    with pytest.raises(ValueError):
        db.top(1, "coins; DROP TABLE users")


# ---------------------------------------------------------------- memory: db + filters
def test_memory_db_cap_dedupe_and_clear(tmp_path):
    path = str(tmp_path / "m.db")
    db = DB(path)
    for i in range(25):
        assert db.mem_add(1, 7, f"fact number {i} about stuff", "auto", 20)
    rows = db.mem_list(1, 7)
    assert len(rows) == 20 and rows[0]["fact"] == "fact number 5 about stuff"  # oldest 5 dropped
    assert not db.mem_add(1, 7, "FACT number 24 about stuff")  # duplicate (case-insens.)
    assert not db.mem_add(1, 7, "number 24 about")             # substring of an existing one
    db.mem_add(1, 8, "likes pizza"); db.mem_add(2, 7, "other guild fact")
    # survives a restart (new connection to the same file)
    db2 = DB(path)
    assert len(db2.mem_list(1, 7)) == 20 and db2.mem_list(2, 7)[0]["fact"] == "other guild fact"
    assert db2.mem_clear(1, 7) == 20 and db2.mem_list(1, 7) == [] and len(db2.mem_list(1, 8)) == 1
    assert db2.mem_clear(1) == 1 and db2.mem_list(2, 7)  # guild wipe doesn't touch other guilds


@pytest.mark.parametrize("fact,ok", [
    ("likes valorant", True), ("has a pet raccoon named Gamble", True), ("calls Jake 'bozo' as a bit", True),
    ("said he'd start going to the gym", True), ("main is Jett in valorant", True),
    ("phone number is 555-123-4567", False), ("lives at 12 Oak Street", False), ("my address is somewhere", False),
    ("email is bob@example.com", False), ("check https://evil.example", False), ("real name is John Smith", False),
    ("is a retard", False), ("says n1gga", False), ("makes freaky maid memes", True), ("is a fucking menace", True), ("wants to kms", False),
    ("password is hunter2", False), ("123456789", False), ("ok", False), ("x" * 200, False),
])
def test_sanitize_fact(fact, ok):
    assert (memory.sanitize_fact(fact) is not None) == ok


def test_sanitize_strips_pings():
    assert memory.sanitize_fact("<@123> is cool, @everyone") == "is cool,"


def test_parse_extraction_variants():
    f, lore = memory.parse_extraction('```json\n{"facts": ["likes cs2", "phone 555 123 4567"], "lore": ["the server hates Mondays"]}\n```')
    assert f == ["likes cs2"] and lore == ["the server hates Mondays"]
    assert memory.parse_extraction('["likes tea", {"fact": "main is Jett"}]') == (["likes tea", "main is Jett"], [])
    assert memory.parse_extraction("no idea") == ([], []) and memory.parse_extraction(None) == ([], [])
    assert memory.parse_extraction('{"facts": "oops"}') == ([], [])


def test_store_facts_and_block():
    db = DB()
    n = memory.store_facts(db, 1, 7, ["likes tea", "phone is 555-123-4567", "likes tea", "hates Mondays"])
    assert n == 2
    memory.store_facts(db, 1, memory.LORE_ID, ["server runs on spite"])
    memory.store_facts(db, 1, 8, ["rival of Alice"])
    block = memory.build_block(db, 1, 7, "Alice", [(8, "Bob"), (7, "Alice")])
    assert "likes tea" in block and "hates Mondays" in block and "About Bob: rival of Alice" in block and "server runs on spite" in block
    assert block.count("About Alice") == 1  # speaker isn't repeated as an 'other'
    assert memory.build_block(db, 2, 7, "Alice") == ""
