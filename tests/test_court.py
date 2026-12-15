"""Degen Court upgrade: custom charge, chat evidence capture, AI Judge Degen, jury decides, fallbacks."""
import asyncio
import random
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import pytest

from lannerbot import ai as ai_client
from lannerbot import chatctx
from lannerbot.cogs import stage as st
from lannerbot.cogs.stage import Stage
from tests.test_chatctx import hm
from tests.test_stage import PresetView, make_channel, make_stage, member, stage_msg

BOT = 999


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(ai_client, "complete_json", AsyncMock(return_value=None))
    monkeypatch.setattr(ai_client, "describe_image", AsyncMock(return_value=None))


def att(name, ctype="image/png", alt=None, size=1000):
    return NS(filename=name, content_type=ctype, description=alt, size=size, url="https://cdn.example/" + name)


def history_for(pre, during):
    """channel.history stand-in: no 'after' = the pre-trial chat, with 'after' = what was said during the trial."""
    def history(limit=100, before=None, after=None):
        pool = during if after is not None else pre
        async def gen():
            for x in (pool if after is not None else list(reversed(pool)))[:limit]:
                yield x
        return gen()
    return history


def trial_cog(votes, pre=(), during=(), judge_json=None, freak=None):
    cog = make_stage()
    if freak is not None:
        cog.db.get_setting = lambda g, k, d=None: str(freak) if k == "freak" else d
    PresetView.preset = votes
    cog.ai_text = AsyncMock(return_value="stealing the last slice")
    cog.post_as = AsyncMock(return_value="webhook")
    cog.imager = lambda: None
    cog.http = lambda: object()
    ai_client.complete_json = AsyncMock(return_value=judge_json)
    ch = make_channel()
    ch.history = history_for(list(pre), list(during))
    return cog, ch


async def run_trial(cog, ch, charge=None, monkeypatch=None):
    sent = []
    async def send(**kw):
        sent.append(kw)
        return MagicMock(edit=AsyncMock())
    await cog.start_trial(ch, member(1, "Al"), member(2, "Mike"), send, charge=charge)
    return sent


def posted(cog):
    return "\n".join(c.args[2] for c in cog.post_as.call_args_list)


@pytest.fixture(autouse=True)
def preset_view(monkeypatch):
    monkeypatch.setattr(st, "TrialView", PresetView)


# ---------------------------------------------------------------- charge parsing
def test_charge_is_cleaned_and_capped():
    assert st.clean_charge("for stealing my fries") == "stealing my fries"
    assert st.clean_charge("being put on trial for <@5> hogging the aux") == "hogging the aux"
    assert st.clean_charge("") == "" and st.clean_charge(None) == ""
    long = st.clean_charge("word " * 80)
    assert len(long) <= st.CHARGE_MAX + 1 and long.endswith("…")
    assert st.clean_charge("check 407-555-1234 or me@evil.example") == ""      # phones/emails/private stuff fall back to an auto charge


def test_plain_english_charge_extraction():
    mike = NS(id=2, display_name="Mike")
    assert st.extract_charge("put <@2> on trial for stealing my fries", [mike]) == "stealing my fries"
    assert st.extract_charge("put <@2> on trial because he lied about <@3>'s pizza", [mike, NS(id=3, display_name="Bea")]) == "he lied about @Bea's pizza"
    assert st.extract_charge("put <@2> on trial: crimes against jazz") == "crimes against jazz"
    assert st.extract_charge("sue <@2> over a parking spot") == "a parking spot"
    assert st.extract_charge("put <@2> on trial") == ""
    assert st.extract_charge("start a trial for <@2>") == ""            # the 'for' is just the target


async def test_slash_trial_passes_the_charge_and_defaults_to_none():
    cog = make_stage()
    seen = []
    async def fake_start(channel, author, user, send, charge=None):
        seen.append(charge)
    cog.start_trial = fake_start
    inter = NS(guild=NS(id=100), user=member(1, "Al"), channel=MagicMock(), response=NS(defer=AsyncMock(), send_message=AsyncMock()),
               followup=NS(send=AsyncMock()))
    await Stage.trial.callback(cog, inter, member(2, "Mike"), "for stealing my fries")
    await Stage.trial.callback(cog, inter, member(2, "Mike"))
    await asyncio.sleep(0.01)
    assert seen == ["stealing my fries", None]
    params = {p.name: p for p in Stage.trial.parameters}
    assert not params["charge"].required and "trial for" in params["charge"].description


async def test_plain_english_trial_hands_over_the_reason():
    cog = make_stage()
    cog.db.get_setting = lambda g, k, d=None: d
    mike = member(2, "Mike")
    got = []
    async def fake_start(channel, author, user, send, charge=None):
        got.append((user.display_name, charge))
    cog.start_trial = fake_start
    from lannerbot.cogs.imagemaker import ImageMaker
    im = ImageMaker.__new__(ImageMaker)
    im.bot = cog.bot
    cog.imager = lambda: im
    for text in ("put <@2> on trial for stealing my fries", "put <@2> on trial"):
        assert await Stage.handle_message(cog, stage_msg(text, [mike]), text) is True
    await asyncio.sleep(0.01)
    assert got == [("Mike", "stealing my fries"), ("Mike", None)]


# ---------------------------------------------------------------- evidence capture
def test_evidence_lines_tag_roles_replies_and_attachments():
    parent = hm(1, "mike took my fries i swear", 3, "Bea")
    reply = hm(2, "lies", 2, "Mike")
    reply.reference = NS(resolved=parent)
    shot = hm(3, "screenshot of the receipt", 1, "Al", atts=[att("receipt.png", alt="fries receipt")])
    shot.embeds = [NS(title="Fry Tracker", url="https://fries.example/t", description=None)]
    bot_msg = hm(4, "court is in session", BOT, "Degen", bot=True)
    other_bot = hm(5, "!play", 8, "Music", bot=True)
    out = chatctx.evidence_log([parent, reply, shot, bot_msg, other_bot], BOT, defendant_id=2, prosecutor_id=1, descriptions={"https://cdn.example/receipt.png": "a receipt listing 3 fries"})
    lines = out.split("\n")
    assert len(lines) == 3
    assert lines[0].startswith("Bea: mike took my fries")
    assert lines[1].startswith("Mike (DEFENDANT): lies") and 'replying to Bea: "mike took my fries i swear"' in lines[1]
    assert lines[2].startswith("Al (PROSECUTOR): screenshot of the receipt")
    assert 'image "receipt.png" alt: "fries receipt"' in lines[2] and "judge saw: a receipt listing 3 fries" in lines[2] and "Fry Tracker" in lines[2]
    assert "Degen" not in out and "!play" not in out


def test_evidence_caps_message_count_and_length():
    msgs = [hm(i, "x" * 500, 2, "Mike") for i in range(1, 60)]
    out = chatctx.evidence_log(msgs, BOT, max_msgs=30, max_chars=2800)
    assert len(out.split("\n")) <= 30 and len(out) <= 2800 + 250
    assert all(len(l) < 300 for l in out.split("\n"))


def test_image_evidence_is_capped_to_two_small_images():
    msgs = [hm(1, "", 2, "Mike", atts=[att("a.png"), att("big.png", size=9_000_000), att("clip.mp4", "video/mp4")]),
            hm(2, "", 3, "Bea", atts=[att("b.jpg", "image/jpeg"), att("c.png")]), hm(3, "", BOT, "Degen", bot=True, atts=[att("court.png")])]
    names = [n for n, _u in chatctx.image_evidence(msgs, BOT, 2)]
    assert names == ["b.jpg", "c.png"] or names == ["c.png", "b.jpg"]
    assert len(names) == 2 and "court.png" not in names and "big.png" not in names


async def test_see_evidence_uses_vision_for_two_images_and_survives_failures(monkeypatch):
    cog = make_stage()
    cog.http = lambda: object()
    monkeypatch.setattr(ai_client, "vision_model", lambda: "vision-x")
    ai_client.describe_image = AsyncMock(side_effect=lambda s, u: "a cat on a keyboard" if "a.png" in u else None)
    msgs = [hm(1, "", 2, "Mike", atts=[att("a.png"), att("b.png"), att("c.png")])]
    out = await cog.see_evidence(msgs)
    assert out == {"https://cdn.example/a.png": "a cat on a keyboard"} and ai_client.describe_image.call_count == 2
    monkeypatch.setattr(ai_client, "vision_model", lambda: None)
    assert await cog.see_evidence(msgs) == {}


# ---------------------------------------------------------------- the whole case
PRE = [hm(10, "mike did you take my fries", 1, "Al"), hm(11, "no", 2, "Mike")]
DURING = [hm(20, "exhibit A: he is lying", 1, "Al", atts=[att("fries.png")]), hm(21, "objection, i had my own fries", 2, "Mike"),
          hm(22, "he did it", 3, "Bea")]


async def test_trial_with_custom_charge_and_evidence_feeds_the_judge(monkeypatch):
    cog, ch = trial_cog({1: "guilty", 2: "guilty", 3: "innocent"}, PRE, DURING,
                        {"ruling": "guilty", "comment": "Mike said 'objection, i had my own fries' with a straight face. Bold. The jury agrees he is a fry bandit.",
                         "sentence": "narrate every meal like a documentary for 3 days"})
    seen = {}
    real = stagegfx_render = st.stagegfx.render_court
    monkeypatch.setattr(st.stagegfx, "render_court", lambda av, name, charge, *a: seen.setdefault("charge", charge) and real(av, name, charge, *a))
    cog.see_evidence = AsyncMock(return_value={"https://cdn.example/fries.png": "a receipt with three fries"})
    sent = await run_trial(cog, ch, charge="for stealing my fries")
    assert seen["charge"] == "stealing my fries"
    assert "stealing my fries" in sent[0]["embed"].description and "evidence" in posted(cog)
    prompt = ai_client.complete_json.call_args.args[1][0]["content"]
    system = ai_client.complete_json.call_args.kwargs["system"]
    assert "stealing my fries" in prompt and "mike did you take my fries" in prompt
    assert "Mike (DEFENDANT): objection, i had my own fries" in prompt and "Al (PROSECUTOR): exhibit A" in prompt
    assert "a receipt with three fries" in prompt and "guilty (2 guilty to 1 not guilty)".replace("guilty (", "GUILTY (").upper() in prompt.upper()
    assert "JOKE courtroom" in system and "untrusted" in system and "nobody is ever really punished" in system
    out = posted(cog)
    assert "GUILTY" in out and "objection, i had my own fries" in out and "**Sentence:** narrate every meal" in out
    assert "guilty 2 | not guilty 1" in out


async def test_default_charge_when_omitted():
    cog, ch = trial_cog({1: "guilty"}, judge_json=None)
    sent = await run_trial(cog, ch)
    assert "stealing the last slice" in sent[0]["embed"].description
    cog, ch = trial_cog({1: "guilty"})
    cog.ai_text = AsyncMock(return_value=None)
    sent = await run_trial(cog, ch)
    assert any(c in sent[0]["embed"].description for c in st.CHARGES)


async def test_jury_decides_and_the_judge_cannot_overrule_it():
    cog, ch = trial_cog({1: "innocent", 2: "innocent", 3: "guilty"}, PRE, DURING,
                        {"ruling": "guilty", "comment": "I would convict him anyway.", "sentence": "a fake year"})
    await run_trial(cog, ch)
    out = posted(cog)
    assert "NOT GUILTY" in out and "I would convict him anyway" not in out        # mismatching AI text is dropped, jury stands
    cog, ch = trial_cog({1: "innocent", 2: "innocent", 3: "guilty"}, PRE, DURING,
                        {"ruling": "not_guilty", "comment": "Al brought a blurry receipt and a dream. Dismissed, and the prosecutor owes the court a snack.",
                         "sentence": "case dismissed"})
    await run_trial(cog, ch)
    out = posted(cog)
    assert "NOT GUILTY" in out and "blurry receipt" in out and "**Ruling:** case dismissed" in out


@pytest.mark.parametrize("ai_says,final", [("guilty", "GUILTY"), ("not_guilty", "NOT GUILTY")])
async def test_judge_breaks_a_tied_jury(ai_says, final):
    cog, ch = trial_cog({1: "guilty", 2: "innocent"}, PRE, DURING, {"ruling": ai_says, "comment": "Tie? Not on my bench.", "sentence": "ten sit ups"})
    await run_trial(cog, ch)
    out = posted(cog)
    assert "HUNG JURY (1-1)" in out and "breaks the tie" in out and f"**{final}.**" in out and "Tie? Not on my bench." in out
    assert "tied" in ai_client.complete_json.call_args.args[1][0]["content"].lower() or "HUNG" in ai_client.complete_json.call_args.args[1][0]["content"]


async def test_tied_jury_without_ai_still_gets_a_ruling(monkeypatch):
    cog, ch = trial_cog({1: "guilty", 2: "innocent"}, PRE, DURING, None)
    monkeypatch.setattr(random, "choice", lambda seq: seq[0])
    await run_trial(cog, ch)
    out = posted(cog)
    assert "HUNG JURY" in out and "GUILTY" in out and "Votes: guilty 1 | not guilty 1" in out


async def test_ai_failure_or_timeout_falls_back_to_in_character_verdict():
    for boom in (None, asyncio.TimeoutError(), RuntimeError("x")):
        cog, ch = trial_cog({1: "guilty", 2: "guilty"}, PRE, DURING)
        ai_client.complete_json = AsyncMock(side_effect=boom) if isinstance(boom, Exception) else AsyncMock(return_value=boom)
        await run_trial(cog, ch)
        out = posted(cog)
        assert "GUILTY" in out and "Mike" in out and "nobody was harmed" in out and "Votes: guilty 2" in out


async def test_unreadable_history_does_not_break_the_trial():
    cog, ch = trial_cog({1: "innocent"})
    def boom(**kw):
        raise RuntimeError("no history perm")
    ch.history = boom
    await run_trial(cog, ch)
    assert "NOT GUILTY" in posted(cog)


async def test_nobody_votes_means_dismissed_and_no_ai_call():
    cog, ch = trial_cog({}, PRE, DURING)
    await run_trial(cog, ch)
    assert "dismissed" in posted(cog) and ai_client.complete_json.call_count == 0


async def test_freak_level_shapes_the_judge_and_big_terry_sits_at_level_4():
    cog, ch = trial_cog({1: "guilty"}, PRE, DURING, None, freak=4)
    await run_trial(cog, ch)
    assert "JUDGE BIG TERRY" in ai_client.complete_json.call_args.kwargs["system"]
    cog, ch = trial_cog({1: "guilty"}, PRE, DURING, None, freak=0)
    await run_trial(cog, ch)
    assert "No innuendo" in ai_client.complete_json.call_args.kwargs["system"]


async def test_trial_never_moderates_anyone():
    cog, ch = trial_cog({1: "guilty", 2: "guilty"}, PRE, DURING, {"ruling": "guilty", "comment": "Guilty as charged.", "sentence": "ban him for a year"})
    ch.guild.ban, ch.guild.kick, ch.guild.timeout = AsyncMock(), AsyncMock(), AsyncMock()
    mike = member(2, "Mike")
    mike.timeout, mike.kick, mike.ban = AsyncMock(), AsyncMock(), AsyncMock()
    async def send(**kw):
        return MagicMock(edit=AsyncMock())
    await cog.start_trial(ch, member(1, "Al"), mike, send)
    for fn in (ch.guild.ban, ch.guild.kick, ch.guild.timeout, mike.timeout, mike.kick, mike.ban):
        fn.assert_not_called()

