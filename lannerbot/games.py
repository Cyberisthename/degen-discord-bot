"""Pure game / economy logic for the Degen features (no Discord, fully testable)."""
from __future__ import annotations

import math
import random
import re
from collections import Counter
from itertools import product

# ---------------------------------------------------------------- items / shop
ITEMS = {
    "shield":   {"emoji": "🛡️", "name": "Shield", "price": 750, "desc": "Blocks the next rob against you (auto-used)."},
    "charm":    {"emoji": "🍀", "name": "Lucky Charm", "price": 600, "desc": "/use: +15% success on crime & rob for 30 min."},
    "xpboost":  {"emoji": "⚡", "name": "XP Boost", "price": 500, "desc": "/use: double chat XP for 1 hour."},
    "jailcard": {"emoji": "🃏", "name": "Get Out of Jail Free", "price": 1200, "desc": "/use (or /bail): walk out of jail."},
    "lootbox":  {"emoji": "📦", "name": "Loot Box", "price": 400, "desc": "/use: random coins (or a rare item)."},
    "ring":     {"emoji": "💍", "name": "Ring", "price": 1500, "desc": "Needed for /marry."},
    "petfood":  {"emoji": "🍖", "name": "Pet Food", "price": 80, "desc": "/pet feed uses one."},
}
SELL_RATE = 0.5


def item_key(raw):
    s = (raw or "").strip().lower().replace(" ", "")
    for k, v in ITEMS.items():
        if s in (k, v["name"].lower().replace(" ", "")):
            return k
    return None


def lootbox_roll(rng=random):
    """-> ('coins', n) or ('item', key). Average coin payout is a bit under the 400 price."""
    r = rng.random()
    if r < 0.08:
        return "item", rng.choice(["shield", "charm", "xpboost", "jailcard"])
    if r < 0.55:
        return "coins", rng.randint(50, 300)
    if r < 0.90:
        return "coins", rng.randint(300, 700)
    return "coins", rng.randint(700, 2500)


# ---------------------------------------------------------------- crime / beg / jail
CRIME_COOLDOWN = 45 * 60
JAIL_TIME = 20 * 60
BAIL_COST = 250


def crime_outcome(rng=random, bonus=0.0):
    """-> (kind, coins). kind in 'win', 'fine', 'jail'."""
    if rng.random() < 0.55 + bonus:
        return "win", rng.randint(150, 650)
    if rng.random() < 0.4:
        return "jail", 0
    return "fine", rng.randint(80, 300)


def beg_outcome(rng=random):
    if rng.random() < 0.25:
        return 0
    return rng.randint(5, 60)


def weekly_reward(streak=1):
    return 2000 + min(streak, 10) * 100


# ---------------------------------------------------------------- heist
def heist_chance(n):
    return min(0.35 + 0.08 * n, 0.75)


def heist_multiplier(n):
    return 1.6 + 0.05 * n


def heist_resolve(n, rng=random):
    return rng.random() < heist_chance(n)


# ---------------------------------------------------------------- lottery
LOTTERY_PRICE = 100
LOTTERY_MAX_TICKETS = 50


def lottery_pick(tickets_by_user, rng=random):
    """Weighted pick. Returns (winner_id, pot_tickets) or (None, 0)."""
    total = sum(tickets_by_user.values())
    if not total:
        return None, 0
    users = sorted(tickets_by_user)
    return rng.choices(users, [tickets_by_user[u] for u in users], k=1)[0], total


# ---------------------------------------------------------------- mines
MINES_W, MINES_H = 5, 4  # 20 tiles; the 5th button row is for Cash out


def mines_multiplier(total, mines, picks, edge=0.03):
    """Fair multiplier after `picks` safe tiles, minus house edge."""
    m = 1.0
    for k in range(picks):
        m *= (total - k) / (total - mines - k)
    return max(1.0, round(m * (1 - edge), 2)) if picks else 1.0


def mines_board(total, mines, rng=random):
    return set(rng.sample(range(total), mines))


# ---------------------------------------------------------------- plinko
PLINKO_ROWS = 8
PLINKO = {
    "low":  [4, 1.6, 1.2, 1, 0.5, 1, 1.2, 1.6, 4],
    "med":  [11, 3, 1.3, 0.7, 0.4, 0.7, 1.3, 3, 11],
    "high": [26, 4, 1.5, 0.3, 0.2, 0.3, 1.5, 4, 26],
}


def plinko_drop(rng=random):
    """-> list of 0/1 (left/right) per row; slot = sum."""
    return [rng.randint(0, 1) for _ in range(PLINKO_ROWS)]


def plinko_rtp(risk):
    return sum(math.comb(PLINKO_ROWS, k) * m for k, m in enumerate(PLINKO[risk])) / 2 ** PLINKO_ROWS


# ---------------------------------------------------------------- hi-lo
HILO_NAMES = {11: "J", 12: "Q", 13: "K", 14: "A"}


def card_name(v):
    return HILO_NAMES.get(v, str(v))


def hilo_prob(cur, guess):
    """Chance the next rank (uniform 2..14) is strictly higher/lower."""
    return ((14 - cur) if guess == "higher" else (cur - 2)) / 13


def hilo_step_mult(cur, guess, edge=0.03):
    p = hilo_prob(cur, guess)
    return 0 if p <= 0 else (1 - edge) / p


def hilo_correct(cur, nxt, guess):
    return nxt > cur if guess == "higher" else nxt < cur


# ---------------------------------------------------------------- scratch card
SCRATCH_SYMBOLS = ["🪙", "🍀", "💎", "👑", "🔥"]
SCRATCH_WEIGHTS = [40, 25, 17, 12, 6]
SCRATCH_MULT = {"🪙": 0.5, "🍀": 1, "💎": 2, "👑": 5, "🔥": 20}


def scratch_card(rng=random):
    return rng.choices(SCRATCH_SYMBOLS, SCRATCH_WEIGHTS, k=6)


def scratch_multiplier(cells):
    best = 0
    for sym, n in Counter(cells).items():
        if n >= 3:
            best = max(best, SCRATCH_MULT[sym] * (1 if n == 3 else 2 if n == 4 else 4))
    return best


def scratch_rtp():
    tot = sum(SCRATCH_WEIGHTS)
    rtp = 0.0
    for combo in product(range(len(SCRATCH_SYMBOLS)), repeat=6):
        p = 1.0
        for i in combo:
            p *= SCRATCH_WEIGHTS[i] / tot
        rtp += p * scratch_multiplier([SCRATCH_SYMBOLS[i] for i in combo])
    return rtp


# ---------------------------------------------------------------- cartoon russian roulette
RR_CHAMBERS = 6


def rr_multiplier(pulls_survived, edge=0.03):
    m = 1.0
    for k in range(min(pulls_survived, RR_CHAMBERS - 1)):
        m *= (RR_CHAMBERS - k) / (RR_CHAMBERS - k - 1)
    return round(m * (1 - edge), 2) if pulls_survived else 1.0


# ---------------------------------------------------------------- horse race
HORSES = [
    ("🐎", "Sir Gambles-a-Lot", 30),
    ("🏇", "Degen Dash", 25),
    ("🦄", "Rug Pull", 20),
    ("🐴", "Paper Hands", 15),
    ("🫏", "Dark Horse", 10),
]
HORSE_EDGE = 0.05
TRACK = 12


def horse_odds(idx):
    total = sum(h[2] for h in HORSES)
    return round((1 - HORSE_EDGE) * total / HORSES[idx][2], 2)


def horse_race(rng=random, frames=4):
    """-> (winner_idx, [positions per frame]); the winner always crosses first."""
    winner = rng.choices(range(len(HORSES)), [h[2] for h in HORSES], k=1)[0]
    finals = [TRACK if i == winner else rng.randint(TRACK // 2, TRACK - 1) for i in range(len(HORSES))]
    out, prev = [], [0] * len(HORSES)
    for f in range(1, frames + 1):
        cur = []
        for i, fin in enumerate(finals):
            pos = round(fin * f / frames + (rng.uniform(-1.2, 1.2) if f < frames else 0))
            pos = max(prev[i], min(pos, fin if f == frames else TRACK - 1))
            cur.append(pos)
        out.append(cur)
        prev = cur
    return winner, out


# ---------------------------------------------------------------- tic tac toe
TTT_LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]


def ttt_winner(board):
    """board: list of 9 of None/'X'/'O'. -> 'X', 'O', 'draw' or None."""
    for a, b, c in TTT_LINES:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a]
    return "draw" if all(board) else None


# ---------------------------------------------------------------- rock paper scissors
RPS = ["rock", "paper", "scissors"]
RPS_EMOJI = {"rock": "🪨", "paper": "📄", "scissors": "✂️"}


def rps_winner(a, b):
    """-> 0 draw, 1 a wins, 2 b wins."""
    if a == b:
        return 0
    return 1 if (RPS.index(a) - RPS.index(b)) % 3 == 1 else 2


# ---------------------------------------------------------------- wordle
def wordle_score(guess, answer):
    """-> list of 'g' (green) / 'y' (yellow) / 'b' (black)."""
    guess, answer = guess.lower(), answer.lower()
    res = ["b"] * len(guess)
    left = Counter()
    for i, (g, a) in enumerate(zip(guess, answer)):
        if g == a:
            res[i] = "g"
        else:
            left[a] += 1
    for i, g in enumerate(guess):
        if res[i] == "b" and left[g] > 0:
            res[i] = "y"
            left[g] -= 1
    return res


WORDLE_EMOJI = {"g": "🟩", "y": "🟨", "b": "⬛"}


def wordle_row(guess, answer):
    return "".join(WORDLE_EMOJI[c] for c in wordle_score(guess, answer))


WORDLE_WORDS = """about above actor adapt admit adult after again agent agree ahead alarm album alert alien align alike alive allow alone along alter among angel anger angle angry ankle apart apple apply arena argue arise armor aroma array arrow aside asset avoid awake award aware badge baker basic basis beach beard beast begin being below bench berry bible bigot black blade blame blank blast blaze bleed blend bless blind block blood bloom board boast bonus boost booth brain brake brand brave bread break breed brick bride brief bring broad broke brown brush build bunch burst buyer cabin cable candy carry catch cause chain chair chalk champ chaos charm chase cheap check cheek cheer chess chest chief child chill chunk civil claim class clean clear clerk click cliff climb clock close cloth cloud clown coach coast color couch could count court cover crack craft crane crash crazy cream crime crisp cross crowd crown crush curve cycle daily dance dealt death debut delay depth devil diary dirty dodge doing donor doubt dozen draft drain drama dream dress drift drill drink drive eager early earth eight elbow elite empty enemy enjoy enter entry equal error essay event every exact exist extra fable faith false fancy fatal feast fence fever fiber field fifth fifty fight final first flame flash fleet flesh float flood floor flour fluid focus force forge forth forty forum found frame frank fraud fresh front frost fruit funny ghost giant given glass globe glory glove going grace grade grain grand grant grape grass grave great green greet grief grill grind gross group grown guard guess guest guide habit happy harsh heart heavy hedge hello hobby honey honor horse hotel house human humor hurry ideal image imply index inner input irony issue ivory jelly joint joker judge juice karma knife knock known label labor large laser later laugh layer learn lease least leave legal lemon level light limit linen liver lobby local logic loose lover lower loyal lucky lunch magic major maker march match maybe mayor medal media melon mercy merge merit metal meter might minor mirror model money month moral motor mount mouse mouth movie music naive nerve never newly night noble noise north novel nurse occur ocean offer often olive onion opera orbit order other ought outer owner paint panel panic paper party pasta patch pause peace pearl phase phone photo piano piece pilot pitch pixel pizza place plain plane plant plate plaza point polar pound power press price pride prime print prior prize proof proud prove pulse punch pupil queen query quest quick quiet quite quote radar radio raise rally ranch range rapid ratio reach react ready realm rebel refer relax reply rider ridge rifle right rigid risky rival river robot rocky rough round route royal rugby rural sadly saint salad sauce scale scare scene scope score scout screw sense serve seven shade shake shall shape share sharp sheep sheet shelf shell shift shine shirt shock shoot shore short shout sight silly since sixth skill skirt skull sleep slice slide small smart smell smile smoke snake solid solve sorry sound south space spare spark speak speed spell spend spice spine spoon sport spray squad stack staff stage stair stake stamp stand start state steak steel stick still stock stone store storm story strip stuck study stuff style sugar suite sunny super sweet swing sword table taste teach teeth tempo thank theft theme thick thing think third those three throw thumb tiger tight timer title toast today token tooth topic total touch tough towel tower toxic trace track trade trail train trash treat trend trial tribe trick troop truck truly trust truth twice uncle under union unity until upper upset urban usage usual valid value vapor video villa vinyl viral virus visit vital vivid vocal voice voter wagon waste watch water weigh weird whale wheel where which while white whole whose widow width witch woman world worry worth would wound wrist write wrong yield young youth zebra""".split()
WORDLE_WORDS = sorted({w for w in WORDLE_WORDS if len(w) == 5 and w.isalpha() and w != "bigot"})

# ---------------------------------------------------------------- hangman
HANGMAN_WORDS = """javascript keyboard discord server gaming minecraft fortnite pizza internet streamer emoji
controller headset roblox youtube tiktok meme legend champion trophy jackpot casino gambler lottery raccoon
dragon pirate treasure monster wizard zombie vampire robot galaxy planet rocket volcano thunder blizzard
sandwich burger chicken popcorn chocolate milkshake pancake skateboard basketball football homework teacher
weekend birthday vacation airplane hamburger spaghetti dinosaur elephant crocodile butterfly computer smartphone""".split()
HANGMAN_STAGES = ["😀", "🙂", "😐", "😟", "😨", "😱", "💀"]


def hangman_mask(word, guessed):
    return " ".join(c.upper() if c in guessed else "＿" for c in word)


# ---------------------------------------------------------------- emoji guess
EMOJI_PUZZLES = [
    ("🦁👑", "lion king"), ("🕷️🧍", "spiderman"), ("🧊❄️👸", "frozen"), ("🐠🔍", "finding nemo"),
    ("🦇🧍", "batman"), ("🚢🧊💔", "titanic"), ("🧙‍♂️💍", "lord of the rings"), ("⚡👓🧙", "harry potter"),
    ("🍕🐢🥷", "ninja turtles"), ("🦈🌊", "jaws"), ("👻🚫", "ghostbusters"), ("🤖🚗", "transformers"),
    ("⛏️🧱", "minecraft"), ("🐦💥🐷", "angry birds"), ("🍄👨‍🔧", "mario"), ("👾🕹️", "pacman"),
    ("📱🎵", "tiktok"), ("🔫🧱🏝️", "fortnite"), ("🧟🌱", "plants vs zombies"), ("🏠😱👦", "home alone"),
    ("🦖🏞️", "jurassic park"), ("🐀👨‍🍳", "ratatouille"), ("🤠🧸", "toy story"), ("🚀🌌⚔️", "star wars"),
    ("🧽🍍", "spongebob"), ("🐭🏰", "mickey mouse"), ("🍎📱", "iphone"), ("🔴🟦🟨🟩", "google"),
    ("🕶️💊🐇", "the matrix"), ("🦸‍♂️🛡️⭐", "captain america"), ("🦸‍♂️🔨⚡", "thor"), ("🐼🥋", "kung fu panda"),
    ("🎃👻🍬", "halloween"), ("🎅🦌🎁", "christmas"), ("🏀🐰", "space jam"), ("🧞‍♂️🪔", "aladdin"),
]


def norm_answer(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def emoji_answer_ok(guess, answer):
    return norm_answer(guess) == norm_answer(answer)


# ---------------------------------------------------------------- market
SYMBOLS = {
    # sym: (name, base price, volatility per 5-minute tick)
    "DEGE": ("DegenCoin", 100, 0.060),
    "RACC": ("Raccoon Industries", 250, 0.025),
    "COPE": ("Cope & Co", 60, 0.040),
    "MOON": ("Moonshot Labs", 40, 0.080),
    "BROK": ("Broke Boys Bank", 500, 0.015),
    "RUGS": ("RugPull Inc", 15, 0.100),
}
MARKET_FEE = 0.01


def step_price(price, base, vol, rng=random):
    """Random walk with mean reversion; never below 1."""
    revert = 0.02 * math.log(base / max(price, 1))
    shock = rng.gauss(0, vol)
    new = price * math.exp(revert + shock)
    return max(1.0, min(new, base * 20))


def buy_cost(price, qty):
    return math.ceil(price * qty * (1 + MARKET_FEE))


def sell_value(price, qty):
    return int(price * qty * (1 - MARKET_FEE))


# ---------------------------------------------------------------- misc parsing
_DUR = re.compile(r"(\d+)\s*(d|h|m|s)")


def parse_duration(raw):
    """'1h30m' -> seconds; None if unparseable or zero."""
    s = (raw or "").strip().lower().replace(" ", "")
    if not s:
        return None
    if s.isdigit():
        return int(s) * 60  # bare number = minutes
    if not re.fullmatch(r"(?:\d+[dhms])+", s):
        return None
    mult = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    total = sum(int(n) * mult[u] for n, u in _DUR.findall(s))
    return total or None


# ---------------------------------------------------------------- pets
PETS = {
    "raccoon": "🦝", "cat": "🐱", "dog": "🐶", "frog": "🐸", "dragon": "🐲", "capybara": "🦫", "goblin": "👺",
}
PET_PRICE = 1000
PET_HUNGRY_AFTER = 24 * 3600


def pet_level(xp):
    lvl = 1
    while xp >= 100 * lvl * lvl // 2 + 50 * lvl - 50 + 100 and lvl < 30:
        lvl += 1
    return lvl


def pet_work_bonus(level, hungry):
    return 0.0 if hungry else min(0.03 * level, 0.30)


# ---------------------------------------------------------------- achievements
# key: (emoji, name, description, reward, predicate(snapshot))
ACHIEVEMENTS = {
    "first_blood": ("🩸", "First Blood", "Win your first gamble", 100, lambda s: s["won"] > 0),
    "high_roller": ("🎰", "High Roller", "Win 5,000+ coins in one bet", 500, lambda s: s["bigwin"] >= 5000),
    "down_bad": ("📉", "Down Bad", "Lose 5,000+ coins in one bet", 250, lambda s: s["bigloss"] >= 5000),
    "degenerate": ("🃏", "Certified Degenerate", "Play 100 gambling games", 1000, lambda s: s["games"] >= 100),
    "rich": ("💰", "Five Figures", "Hold 10,000 coins", 300, lambda s: s["coins"] >= 10_000),
    "millionaire": ("🤑", "Millionaire", "Hold 1,000,000 coins", 10_000, lambda s: s["coins"] >= 1_000_000),
    "streaker": ("🔥", "On Fire", "7-day daily streak", 500, lambda s: s["streak"] >= 7),
    "criminal": ("🦹", "Career Criminal", "Commit 10 crimes", 400, lambda s: s["crimes"] >= 10),
    "jailbird": ("⛓️", "Jailbird", "Get thrown in jail", 100, lambda s: s["jails"] >= 1),
    "heister": ("💼", "Ocean's Eleven-ish", "Pull off a heist", 500, lambda s: s["heists_won"] >= 1),
    "married": ("💍", "Locked In", "Get married", 300, lambda s: s["married"]),
    "pet_owner": ("🐾", "Pet Parent", "Adopt a pet", 150, lambda s: s["pet"]),
    "investor": ("📈", "Stonks", "Buy your first share", 200, lambda s: s["shares"] > 0),
    "level10": ("⭐", "Chat Addict", "Reach level 10", 750, lambda s: s["level"] >= 10),
    "bounty_hunter": ("🎯", "Bounty Hunter", "Collect a bounty", 400, lambda s: s["bounties"] >= 1),
    "wordler": ("🟩", "Wordler", "Solve a wordle", 200, lambda s: s["wordles"] >= 1),
}


def new_achievements(snapshot, have):
    return [k for k, v in ACHIEVEMENTS.items() if k not in have and v[4](snapshot)]
