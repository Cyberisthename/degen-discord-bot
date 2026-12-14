"""Pure game logic (no Discord, no DB) so it's easy to test offline."""
import hashlib
import itertools
import random
import re

# ---------------------------------------------------------------- bets
def parse_bet(raw, balance, minimum=1):
    """Return (amount, error). Accepts '100', '1k', '2.5k', '1m', 'all', 'half'."""
    s = str(raw).strip().lower().replace(",", "").replace("_", "")
    if s in ("all", "allin", "max"):
        amt = balance
    elif s == "half":
        amt = balance // 2
    else:
        m = re.fullmatch(r"(\d+(?:\.\d+)?)([km]?)", s)
        if not m:
            return None, "That's not a number. Try `100`, `2k`, `half` or `all`."
        amt = int(float(m.group(1)) * {"": 1, "k": 1_000, "m": 1_000_000}[m.group(2)])
    if amt < minimum:
        return None, f"Minimum bet is {minimum} coin{'s' if minimum != 1 else ''}."
    if amt > balance:
        return None, f"You only have {balance:,} coins. Nice try."
    return amt, None


# ---------------------------------------------------------------- slots
SLOT_SYMBOLS = ["🍒", "🍋", "🍇", "🔔", "💎", "7️⃣"]
SLOT_WEIGHTS = [30, 25, 20, 14, 8, 3]
SLOT_TRIPLE = {"🍒": 5, "🍋": 8, "🍇": 12, "🔔": 25, "💎": 60, "7️⃣": 200}
SLOT_PAIR = 1.0  # any two matching symbols: bet back


def spin_slots(rng=random):
    return rng.choices(SLOT_SYMBOLS, SLOT_WEIGHTS, k=3)


def slot_multiplier(reels):
    a, b, c = reels
    if a == b == c:
        return SLOT_TRIPLE[a]
    if a == b or b == c or a == c:
        return SLOT_PAIR
    return 0


def slot_rtp():
    """Exact return-to-player by enumeration."""
    total = sum(SLOT_WEIGHTS)
    rtp = 0.0
    for combo in itertools.product(range(len(SLOT_SYMBOLS)), repeat=3):
        p = 1.0
        for i in combo:
            p *= SLOT_WEIGHTS[i] / total
        rtp += p * slot_multiplier([SLOT_SYMBOLS[i] for i in combo])
    return rtp


# ---------------------------------------------------------------- coinflip / dice
def flip(rng=random):
    return rng.choice(["heads", "tails"])


def roll_2d6(rng=random):
    return rng.randint(1, 6), rng.randint(1, 6)


# ---------------------------------------------------------------- roulette
RED = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}


def roulette_color(n):
    if n == 0:
        return "green"
    return "red" if n in RED else "black"


def spin_roulette(rng=random):
    return rng.randint(0, 36)


def parse_roulette_bet(raw):
    s = str(raw).strip().lower()
    aliases = {"r": "red", "b": "black", "g": "green", "odd": "odd", "even": "even",
               "low": "low", "high": "high", "1-18": "low", "19-36": "high"}
    s = aliases.get(s, s)
    if s in ("red", "black", "odd", "even", "low", "high"):
        return s
    if s.isdigit() and 0 <= int(s) <= 36:
        return int(s)
    if s == "green":
        return 0
    return None


def roulette_multiplier(bet, n):
    """Total returned per coin staked (0 if lost)."""
    if isinstance(bet, int):
        return 36 if bet == n else 0
    if n == 0:
        return 0
    wins = {
        "red": roulette_color(n) == "red",
        "black": roulette_color(n) == "black",
        "odd": n % 2 == 1,
        "even": n % 2 == 0,
        "low": n <= 18,
        "high": n >= 19,
    }[bet]
    return 2 if wins else 0


# ---------------------------------------------------------------- crash
def crash_point(rng=random, edge=0.04):
    """Multiplier at which the rocket explodes (>= 1.00). ~4% instant crash."""
    r = rng.random()
    if r < edge:
        return 1.0
    return min(100.0, max(1.0, int((1 - edge) / (1 - r) * 100) / 100))


def crash_multiplier(tick):
    """Multiplier shown at tick k (k=0 -> 1.00x)."""
    return round(1.0 + 0.12 * tick + 0.015 * tick * tick, 2)


# ---------------------------------------------------------------- blackjack
RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]
SUITS = ["♠️", "♥️", "♦️", "♣️"]


def new_deck(rng=random):
    deck = [(r, s) for r in RANKS for s in SUITS]
    rng.shuffle(deck)
    return deck


def hand_value(hand):
    total, aces = 0, 0
    for r, _ in hand:
        if r == "A":
            aces += 1
            total += 11
        elif r in ("J", "Q", "K"):
            total += 10
        else:
            total += int(r)
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def is_blackjack(hand):
    return len(hand) == 2 and hand_value(hand) == 21


def show_hand(hand, hide_second=False):
    if hide_second:
        return f"`{hand[0][0]}`{hand[0][1]} `?`"
    return " ".join(f"`{r}`{s}" for r, s in hand)


class Blackjack:
    """One round. Player stakes `bet`. Call settle() once finished to get coins returned."""

    def __init__(self, bet, rng=random):
        self.bet = bet
        self.deck = new_deck(rng)
        self.player = [self.deck.pop(), self.deck.pop()]
        self.dealer = [self.deck.pop(), self.deck.pop()]
        self.doubled = False
        self.done = False
        self.result = None
        if is_blackjack(self.player) or is_blackjack(self.dealer):
            self.done = True

    @property
    def stake(self):
        return self.bet * (2 if self.doubled else 1)

    def hit(self):
        self.player.append(self.deck.pop())
        if hand_value(self.player) >= 21:
            self.stand()

    def double(self):
        self.doubled = True
        self.player.append(self.deck.pop())
        self.stand()

    def stand(self):
        while hand_value(self.dealer) < 17:
            self.dealer.append(self.deck.pop())
        self.done = True

    def settle(self):
        """Returns (result_text, coins_returned_to_player_including_stake)."""
        p, d = hand_value(self.player), hand_value(self.dealer)
        stake = self.stake
        pbj, dbj = is_blackjack(self.player), is_blackjack(self.dealer)
        if pbj and dbj:
            res, back = "push", stake
        elif pbj:
            res, back = "blackjack", stake + stake * 3 // 2
        elif dbj:
            res, back = "lose", 0
        elif p > 21:
            res, back = "bust", 0
        elif d > 21:
            res, back = "win", stake * 2
        elif p > d:
            res, back = "win", stake * 2
        elif p == d:
            res, back = "push", stake
        else:
            res, back = "lose", 0
        self.result = res
        return res, back


# ---------------------------------------------------------------- economy
def daily_reward(streak):
    return 200 + 50 * min(streak, 10) + (500 if streak and streak % 7 == 0 else 0)


def next_streak(last_ts, now, current):
    """Streak continues if you claim within 48h of the last claim."""
    if last_ts is None or now - last_ts > 48 * 3600:
        return 1
    return current + 1


def rob_outcome(thief_coins, victim_coins, rng=random, success_chance=0.45):
    """Returns (success, amount). Amount is stolen on success, fined on failure."""
    if rng.random() < success_chance:
        amt = max(1, int(victim_coins * rng.uniform(0.10, 0.30)))
        return True, min(amt, 5000, victim_coins)
    fine = max(25, int(thief_coins * rng.uniform(0.10, 0.20)))
    return False, min(fine, thief_coins)


# ---------------------------------------------------------------- xp
def xp_for_level(level):
    """XP needed to go from `level` to `level+1`."""
    return 5 * level * level + 50 * level + 100


def level_from_xp(xp):
    level = 0
    while xp >= xp_for_level(level):
        xp -= xp_for_level(level)
        level += 1
    return level, xp  # current level, xp into that level


# ---------------------------------------------------------------- fun
def stable_percent(*parts):
    h = hashlib.sha256("|".join(str(p).lower() for p in parts).encode()).digest()
    return int.from_bytes(h[:4], "big") % 101


def comment_for(table, score):
    keys = sorted(table)
    chosen = keys[0]
    for k in keys:
        if score >= k:
            chosen = k
    return table[chosen]


def ship_name(a, b):
    a, b = a.strip() or "A", b.strip() or "B"
    return a[: max(1, len(a) // 2)] + b[len(b) // 2:]
