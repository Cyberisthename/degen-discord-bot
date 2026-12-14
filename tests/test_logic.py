import random

import pytest

from lannerbot import logic as L


def test_parse_bet():
    assert L.parse_bet("100", 500) == (100, None)
    assert L.parse_bet("1k", 5000) == (1000, None)
    assert L.parse_bet("2.5k", 5000) == (2500, None)
    assert L.parse_bet("all", 321) == (321, None)
    assert L.parse_bet("half", 321) == (160, None)
    assert L.parse_bet("1,000", 5000) == (1000, None)
    assert L.parse_bet("0", 100)[0] is None
    assert L.parse_bet("-5", 100)[0] is None
    assert L.parse_bet("abc", 100)[0] is None
    assert L.parse_bet("101", 100)[0] is None
    assert L.parse_bet("all", 0)[0] is None


def test_slots_rtp_is_sane():
    rtp = L.slot_rtp()
    assert 0.90 < rtp < 1.0  # house keeps a small edge, fake coins stay fun


def test_slots_simulation_matches_rtp():
    rng = random.Random(1)
    n = 200_000
    ret = sum(L.slot_multiplier(L.spin_slots(rng)) for _ in range(n)) / n
    assert abs(ret - L.slot_rtp()) < 0.05


def test_slot_multiplier_cases():
    assert L.slot_multiplier(["7️⃣"] * 3) == 200
    assert L.slot_multiplier(["🍒", "🍒", "🍋"]) == 1
    assert L.slot_multiplier(["🍒", "🍋", "🍇"]) == 0


def test_roulette():
    assert L.roulette_color(0) == "green" and L.roulette_color(1) == "red" and L.roulette_color(2) == "black"
    assert L.parse_roulette_bet("RED") == "red"
    assert L.parse_roulette_bet("17") == 17
    assert L.parse_roulette_bet("37") is None
    assert L.parse_roulette_bet("purple") is None
    assert L.roulette_multiplier("red", 1) == 2
    assert L.roulette_multiplier("red", 2) == 0
    assert L.roulette_multiplier("even", 0) == 0
    assert L.roulette_multiplier(7, 7) == 36
    assert L.roulette_multiplier(0, 0) == 36
    assert L.roulette_multiplier("low", 18) == 2 and L.roulette_multiplier("high", 18) == 0


def test_roulette_rtp():
    # exact: all single numbers & outside bets have the same ~97.3% RTP
    for bet in ["red", "black", "odd", "even", "low", "high", 5]:
        total = sum(L.roulette_multiplier(bet, n) for n in range(37)) / 37
        assert abs(total - 36 / 37) < 1e-9


def test_crash_distribution():
    rng = random.Random(7)
    pts = [L.crash_point(rng) for _ in range(100_000)]
    assert min(pts) >= 1.0 and max(pts) <= 100.0
    # cash out at 2x: win rate ~ 0.96/2
    wins = sum(p > 2.0 for p in pts) / len(pts)
    assert 0.44 < wins < 0.51
    assert L.crash_multiplier(0) == 1.0
    assert all(L.crash_multiplier(i + 1) > L.crash_multiplier(i) for i in range(50))


def test_hand_value():
    assert L.hand_value([("A", "♠️"), ("K", "♥️")]) == 21
    assert L.hand_value([("A", "♠️"), ("A", "♥️"), ("9", "♦️")]) == 21
    assert L.hand_value([("K", "♠️"), ("Q", "♥️"), ("5", "♦️")]) == 25
    assert L.is_blackjack([("A", "♠️"), ("10", "♥️")])
    assert not L.is_blackjack([("7", "♠️"), ("7", "♥️"), ("7", "♦️")])
    assert len(set(L.new_deck())) == 52


def fixed_game(player, dealer, bet=100):
    g = L.Blackjack(bet)
    g.player = [(r, "♠️") for r in player]
    g.dealer = [(r, "♥️") for r in dealer]
    g.done = False
    return g


def test_blackjack_settle_outcomes():
    g = fixed_game(["A", "K"], ["9", "8"]); assert g.settle() == ("blackjack", 250)
    g = fixed_game(["A", "K"], ["A", "K"]); assert g.settle() == ("push", 100)
    g = fixed_game(["9", "8"], ["A", "K"]); assert g.settle() == ("lose", 0)
    g = fixed_game(["10", "9"], ["10", "8"]); assert g.settle() == ("win", 200)
    g = fixed_game(["10", "8"], ["10", "8"]); assert g.settle() == ("push", 100)
    g = fixed_game(["10", "7"], ["10", "8"]); assert g.settle() == ("lose", 0)
    g = fixed_game(["10", "6", "9"], ["10", "8"]); assert g.settle() == ("bust", 0)
    g = fixed_game(["10", "7"], ["10", "6", "9"]); assert g.settle() == ("win", 200)
    g = fixed_game(["5", "6"], ["10", "8"], bet=100); g.doubled = True
    assert g.stake == 200 and g.settle() == ("lose", 0)
    g = fixed_game(["10", "9"], ["10", "8"], bet=100); g.doubled = True
    assert g.settle() == ("win", 400)


def test_blackjack_random_play_never_breaks():
    rng = random.Random(3)
    bank = 0
    for _ in range(20_000):
        g = L.Blackjack(100, rng)
        while not g.done:
            if L.hand_value(g.player) < rng.choice([12, 15, 17]):
                g.hit()
            elif len(g.player) == 2 and rng.random() < 0.1:
                g.double()
            else:
                g.stand()
        res, back = g.settle()
        assert 0 <= back <= g.stake * 2.5
        bank += back - g.stake
    # basic-ish random strategy should lose to the house on average
    assert bank < 0


def test_economy_helpers():
    assert L.daily_reward(1) == 250
    assert L.daily_reward(10) == 700
    assert L.daily_reward(14) == 200 + 500 + 500
    assert L.next_streak(None, 1000, 0) == 1
    assert L.next_streak(0, 10 * 3600, 3) == 4
    assert L.next_streak(0, 49 * 3600, 3) == 1
    rng = random.Random(5)
    for _ in range(2000):
        ok, amt = L.rob_outcome(1000, 800, rng)
        assert 0 < amt <= (800 if ok else 1000)
    ok, amt = L.rob_outcome(30, 100, random.Random(0), success_chance=0)
    assert not ok and amt == 25
    ok, amt = L.rob_outcome(10, 100, random.Random(0), success_chance=0)
    assert amt == 10  # can't be fined more than you have
    rate = sum(L.rob_outcome(1000, 1000, rng)[0] for _ in range(20000)) / 20000
    assert 0.40 < rate < 0.50


def test_levels():
    assert L.xp_for_level(0) == 100
    assert L.level_from_xp(0) == (0, 0)
    assert L.level_from_xp(99) == (0, 99)
    assert L.level_from_xp(100) == (1, 0)
    total = 100 + 155
    assert L.level_from_xp(total) == (2, 0)


def test_fun_helpers():
    a = L.stable_percent("ship", 1, 2)
    assert a == L.stable_percent("ship", 1, 2) and 0 <= a <= 100
    assert L.comment_for({0: "x", 50: "y"}, 49) == "x" and L.comment_for({0: "x", 50: "y"}, 50) == "y"
    assert L.ship_name("Lanner", "Bob")
