"""AI scenarios and chaos: /scenario start|act|status|end, /plot_twist, /whatif, /chaos event, /npc summon|list, /fake_news, /wildcard.

The AI narrates; every consequence is fictional (story points, fake HP, suspicion meters, at most a few fake coins from a chaos event).
Nothing here touches anyone's roles, permissions or membership.
"""
from __future__ import annotations

import logging
import random

import discord
from discord import app_commands

from .. import chatctx
from .. import featuredb as fdb
from .. import personality as P
from ..util import BaseCog, coins, embed, BLUE, GOLD, PURPLE, RED, GREEN

log = logging.getLogger("lannerbot.cog.scenarios")
NO_PINGS = discord.AllowedMentions.none()

KINDS = {
    "argument": "a heated (silly) argument where the players take sides and you referee, tracking who is winning",
    "trial": "a dramatic fictional trial of a made-up crime where players are lawyers and witnesses",
    "mystery": "a whodunit with clues, suspects and red herrings that the players investigate",
    "interrogation": "an interrogation room: the players question a suspicious fictional character you play, who slips up over time",
    "debate": "a formal debate with a motion, rounds, and points awarded for good arguments",
    "survival": "a survival scenario (desert island, zombie mall, haunted school trip) with fictional resources and fictional HP",
    "heist": "a cartoon heist of something absurd, with a plan, complications and a getaway",
}
CHAOS_COOLDOWN = 1200
CHAOS_REWARD = 30
CHAOS_CLAIMS = 5
NPCS = {   # extra recurring characters (the Stage cog's Big Terry, Ryuk, Judge and Anchor are summonable too)
    "gary": ("🧾 Tax Goblin Gary", "You are TAX GOBLIN GARY, a tiny bureaucratic goblin who invents absurd fake taxes on everything people say "
             "('that's a 3% vibe tax') and keeps fictional receipts. Petty, polite, relentless."),
    "nana": ("👵 Nana Degen", "You are NANA DEGEN, a sweet but savage grandma who calls everyone 'sweetie', offers imaginary cookies and "
             "delivers devastating backhanded compliments."),
    "kevin": ("☕ Kevin the Intern", "You are KEVIN THE INTERN, an overwhelmed unpaid intern who is terrified of everyone, gets every task "
              "slightly wrong, and over-apologizes."),
    "oracle": ("🔮 The Oracle", "You are THE ORACLE OF QUESTIONABLE PROPHECY, who gives vague, dramatic and wrong predictions about the server's "
               "future in riddles."),
}
STAGE_NPCS = {"terry": "Big Terry", "ryuk": "Ryuk", "judge": "Judge Degen", "anchor": "Dan Degen, News"}
WHATIFS = ("what if the server was a medieval kingdom", "what if everyone's coins turned into potatoes", "what if Degen ran for president",
           "what if the chat was a reality TV show", "what if the group chat had a theme song")


class Scenarios(BaseCog):
    FEATURE = "ai"

    def sys(self, g, role, user_id=None):
        return P.base_system(self.db, g, role, "story", user_id)

    async def recent_lines(self, channel, n=30):
        try:
            msgs = [x async for x in channel.history(limit=n)]
        except Exception:
            return []
        msgs.reverse()
        return [l for l in (chatctx.line_for(x, self.bot.user.id, 200) for x in msgs) if l]

    async def out(self, interaction, title, text, color=PURPLE, view=None):
        text = text or "my narrator brain lagged out. run it back in a sec."
        kw = {"embed": embed(title[:250], text[:4000], color), "allowed_mentions": NO_PINGS}
        if view is not None:
            kw["view"] = view
        return await interaction.followup.send(**kw)

    # ------------------------------------------------------------ scenarios
    scenario = app_commands.Group(name="scenario", description="AI-narrated scenarios: arguments, trials, mysteries, interrogations, survival...",
                                  guild_only=True)

    async def start_story(self, g, channel, user, kind, premise):
        kind = kind if kind in KINDS else random.choice(list(KINDS))
        text = await P.gen_text(self.bot, self.sys(g, (
            f"You are the NARRATOR and game master of {KINDS[kind]}. Open the scenario in under 170 words: set the scene vividly, introduce "
            "the stakes and any fictional characters, and end with a clear prompt for what the players can do (they reply with /scenario act). "
            "Consequences are always fictional (story points, fake HP, suspicion), never real.")), f"Premise: {premise or 'surprise me'}", 330)
        if text:
            fdb.story_start(self.db, g, channel.id, kind, premise or "", user.id, f"NARRATOR: {text}")
        return kind, text

    @scenario.command(name="start", description="Start an AI-narrated scenario in this channel.")
    @app_commands.describe(kind="What kind of scenario", premise="The setup (optional)")
    @app_commands.choices(kind=[app_commands.Choice(name=k, value=k) for k in KINDS])
    async def scenario_start(self, interaction: discord.Interaction, kind: str = "mystery", premise: app_commands.Range[str, 0, 300] = ""):
        if not await P.gate_or_reply(self.bot, interaction):
            return
        kind, text = await self.start_story(interaction.guild.id, interaction.channel, interaction.user, kind, premise)
        await self.out(interaction, f"🎬 Scenario: {kind}", (text or "") + "\n\n-# Act with /scenario act · twist it with /plot_twist · end with /scenario end", BLUE)

    @scenario.command(name="act", description="Do something in the current scenario; the narrator decides what happens.")
    @app_commands.describe(action="What you do or say")
    async def scenario_act(self, interaction: discord.Interaction, action: app_commands.Range[str, 2, 300]):
        g = interaction.guild.id
        s = fdb.story_get(self.db, g, interaction.channel.id)
        if s is None:
            return await interaction.response.send_message("No scenario running here. Start one with /scenario start.", ephemeral=True)
        if not await P.gate_or_reply(self.bot, interaction):
            return
        who = interaction.user.display_name
        text = await P.gen_text(self.bot, self.sys(g, (
            f"You are the NARRATOR of {KINDS.get(s['kind'], 'a scenario')}. Continue the story from the player's action in under 130 words: what "
            "happens, a fictional consequence (story points, fake HP, suspicion, clues), and a hook for what's next. Stay consistent with the "
            "story so far. Players can't control other players or the narrator; if they try to break the scenario, narrate a funny refusal.")),
            "Story so far:\n" + "\n".join(s["log"][-10:]) + f"\n\n{who} does: {action}", 260)
        if text:
            fdb.story_append(self.db, g, interaction.channel.id, f"{who}: {action}")
            fdb.story_append(self.db, g, interaction.channel.id, f"NARRATOR: {text}")
        await self.out(interaction, f"🎭 {who}: {action[:200]}", text, PURPLE)

    @scenario.command(name="status", description="Recap the current scenario.")
    async def scenario_status(self, interaction: discord.Interaction):
        s = fdb.story_get(self.db, interaction.guild.id, interaction.channel.id)
        if s is None:
            return await interaction.response.send_message("No scenario running here.", ephemeral=True)
        log_txt = "\n".join(x[:300] for x in s["log"][-6:])
        await interaction.response.send_message(embed=embed(f"📖 {s['kind']} (premise: {s['premise'] or 'surprise'})"[:250], log_txt[:4000], BLUE),
                                                allowed_mentions=NO_PINGS)

    @scenario.command(name="end", description="End the scenario in this channel with a finale.")
    async def scenario_end(self, interaction: discord.Interaction):
        g = interaction.guild.id
        s = fdb.story_get(self.db, g, interaction.channel.id)
        if s is None:
            return await interaction.response.send_message("No scenario running here.", ephemeral=True)
        if not await P.gate_or_reply(self.bot, interaction):
            fdb.story_end(self.db, g, interaction.channel.id)
            return
        text = await P.gen_text(self.bot, self.sys(g, "Write the finale of this scenario in under 120 words: resolve it, name an MVP player, "
                                                     "one funny epilogue line."), "Story so far:\n" + "\n".join(s["log"][-12:]), 240)
        fdb.story_end(self.db, g, interaction.channel.id)
        if text:
            fdb.news_add(self.db, g, "event", f"A {s['kind']} scenario wrapped up: {text[:200]}")
        await self.out(interaction, "🏁 The End", text, GREEN)

    # ------------------------------------------------------------ twists and alternate universes
    @app_commands.command(name="plot_twist", description="The AI throws an unexpected twist into the current scenario (or the conversation).")
    async def plot_twist(self, interaction: discord.Interaction):
        if not await P.gate_or_reply(self.bot, interaction):
            return
        await self.out(interaction, "🌀 PLOT TWIST", await self.make_twist(interaction), RED)

    async def make_twist(self, interaction):
        g = interaction.guild.id
        s = fdb.story_get(self.db, g, interaction.channel.id)
        if s is not None:
            text = await P.gen_text(self.bot, self.sys(g, "Introduce ONE shocking but fun plot twist into this ongoing story in under 90 words. "
                                                         "It must change the stakes and give players something new to react to."),
                                    "Story so far:\n" + "\n".join(s["log"][-10:]), 200)
            if text:
                fdb.story_append(self.db, g, interaction.channel.id, f"PLOT TWIST: {text}")
            return text
        lines = await self.recent_lines(interaction.channel, 25)
        return await P.gen_text(self.bot, self.sys(g, "Treat the recent chat as an ongoing story and narrate ONE absurd, harmless plot twist about it "
                                                     "in under 80 words, like a TV drama reveal. Use names as written, nothing private or mean-spirited."),
                                "Recent chat:\n" + "\n".join(lines[-25:]), 180)

    @app_commands.command(name="whatif", description="An AI alternate-universe scenario.")
    @app_commands.describe(premise="What if...? (e.g. 'the server was a pirate ship')")
    async def whatif(self, interaction: discord.Interaction, premise: app_commands.Range[str, 3, 200]):
        if not await P.gate_or_reply(self.bot, interaction):
            return
        await self.out(interaction, f"🌌 What if {premise[:200]}", await self.make_whatif(interaction, premise), BLUE)

    async def make_whatif(self, interaction, premise):
        g = interaction.guild.id
        lore = [r["text"] for r in fdb.lore_list(self.db, g, 4)]
        return await P.gen_text(self.bot, self.sys(g, (
            "Write a funny alternate-universe scenario for this Discord server based on the 'what if'. 4-6 short beats (bullet points), "
            "a twist in the middle and a punchline ending. Under 170 words.")),
            f"What if {premise}" + ("\nServer lore you can riff on: " + "; ".join(lore) if lore else ""), 330)

    # ------------------------------------------------------------ chaos events
    chaos = app_commands.Group(name="chaos", description="Server-wide random fictional events.", guild_only=True)

    class ClaimView(discord.ui.View):
        def __init__(self, db, g, reward=CHAOS_REWARD, claims=CHAOS_CLAIMS):
            super().__init__(timeout=180)
            self.db, self.g, self.reward, self.left, self.got = db, g, reward, claims, set()

        @discord.ui.button(label="Grab the loot", style=discord.ButtonStyle.success, emoji="✨")
        async def grab(self, interaction, button):
            if interaction.user.id in self.got:
                return await interaction.response.send_message("You already grabbed some. Greedy.", ephemeral=True)
            if self.left <= 0:
                return await interaction.response.send_message("Too slow, the loot's gone.", ephemeral=True)
            self.left -= 1
            self.got.add(interaction.user.id)
            self.db.credit(self.g, interaction.user.id, self.reward)
            await interaction.response.send_message(f"✨ +{coins(self.reward)} (fake coins). {self.left} grab(s) left.", ephemeral=True)

    @chaos.command(name="event", description="Start a server-wide random (fictional) chaos event.")
    async def chaos_event(self, interaction: discord.Interaction):
        g = interaction.guild.id
        left = self.db.cd_remaining(g, 0, "chaos_event", CHAOS_COOLDOWN)
        if left > 0:
            return await interaction.response.send_message(f"The universe needs **{int(left // 60) + 1} min** to recover from the last chaos event.",
                                                           ephemeral=True)
        if not await P.gate_or_reply(self.bot, interaction):
            return
        await self.run_chaos(interaction)

    async def run_chaos(self, interaction):
        g = interaction.guild.id
        self.db.cd_set(g, 0, "chaos_event")
        data = await P.gen_json(self.bot, self.sys(g, (
            "Invent a server-wide FICTIONAL chaos event for this Discord server. Return ONLY JSON: {\"title\":\"<=50 chars\",\"announcement\":"
            "\"<=300 chars, breaking-news energy\",\"effects\":[\"<=90 chars fictional effect\", \"...\"] (2-3, e.g. 'gravity is now optional "
            "in #general'), \"challenge\":\"<=120 chars a quick fun thing everyone can do in chat\"}. Purely fictional: no real rules, roles, "
            "bans, timeouts or punishments.")), "Go.", 400)
        data = data or {}
        title = P.s(data.get("title"), 60, "THE GREAT COIN METEOR")
        text = P.s(data.get("announcement"), 320, "A meteor made of fake coins just hit the server. Scientists are baffled. Raccoons are thrilled.")
        effects = [P.s(e, 100) for e in (data.get("effects") or []) if isinstance(e, str)][:3]
        effects = [e for e in effects if e] or ["Every message now sounds 20% more dramatic.", "The vibes are legally unstable."]
        challenge = P.s(data.get("challenge"), 140, "Post your best reaction gif to the chaos.")
        body = f"{text}\n\n**Effects (fictional):**\n" + "\n".join(f"• {e}" for e in effects) + f"\n\n**Challenge:** {challenge}\n" \
               f"-# First {CHAOS_CLAIMS} to grab the loot get {coins(CHAOS_REWARD)} fake coins."
        fdb.news_add(self.db, g, "event", f"CHAOS EVENT: {title}. {text[:200]}")
        await self.out(interaction, f"🌋 CHAOS EVENT: {title}", body, RED, view=self.ClaimView(self.db, g))

    # ------------------------------------------------------------ recurring NPCs
    npc = app_commands.Group(name="npc", description="Recurring AI characters who remember their past appearances.", guild_only=True)

    @npc.command(name="summon", description="Bring a recurring AI character into the conversation.")
    @app_commands.describe(character="Who to summon", prompt="What they should react to (default: the recent chat)")
    @app_commands.choices(character=[app_commands.Choice(name=v, value=k) for k, v in STAGE_NPCS.items()]
                          + [app_commands.Choice(name=v[0], value=k) for k, v in NPCS.items()])
    async def npc_summon(self, interaction: discord.Interaction, character: str, prompt: app_commands.Range[str, 0, 300] = ""):
        if not await P.gate_or_reply(self.bot, interaction, ephemeral=True):
            return
        await interaction.followup.send(await self.summon(interaction, character, prompt), ephemeral=True)

    async def summon(self, interaction, character, prompt=""):
        g = interaction.guild.id
        character = character if character in NPCS or character in STAGE_NPCS else random.choice(list(NPCS))
        lines = await self.recent_lines(interaction.channel, 15)
        past = fdb.npc_recent(self.db, g, character, 4)
        if character in NPCS:
            name, role = NPCS[character]
        else:
            from .. import characters as chars
            name, role = STAGE_NPCS[character], chars.CHARACTERS[character]["style"]
        system = P.base_system(self.db, g, role + " You are a RECURRING character in this server: stay consistent with your past lines and "
                                                  "call back to them when it's funny. 1-3 short sentences, in character only.", "fun")
        text = await P.gen_text(self.bot, system, ("Your past appearances here: " + " | ".join(past) + "\n" if past else "") +
                                (f"You were summoned to react to: {prompt}\n" if prompt else "") + "Recent chat:\n" + "\n".join(lines[-15:]), 160)
        if not text:
            return "They didn't show up (the AI is down). Try again in a bit."
        fdb.npc_add(self.db, g, character, text)
        stage = self.bot.get_cog("Stage")
        if character in STAGE_NPCS and stage is not None:
            how = await stage.post_as(interaction.channel, character, text)
            if how:
                return f"Summoned **{name}**."
        try:
            await interaction.channel.send(f"**{name}:** {text}"[:1990], allowed_mentions=NO_PINGS)
            return f"Summoned **{name}**."
        except discord.HTTPException:
            return "I couldn't post in this channel."

    @npc.command(name="list", description="Who can be summoned.")
    async def npc_list(self, interaction: discord.Interaction):
        names = list(STAGE_NPCS.values()) + [v[0] for v in NPCS.values()]
        await interaction.response.send_message("🎭 Recurring characters: " + ", ".join(names), ephemeral=True)

    # ------------------------------------------------------------ fake news
    @app_commands.command(name="fake_news", description="A ridiculous FICTIONAL breaking-news bulletin about this server.")
    async def fake_news(self, interaction: discord.Interaction):
        if not await P.gate_or_reply(self.bot, interaction):
            return
        await self.out(interaction, "🚨 BREAKING (fake) NEWS · Degen News Network", await self.make_fake_news(interaction), RED)

    async def make_fake_news(self, interaction):
        g = interaction.guild.id
        lines = await self.recent_lines(interaction.channel, 30)
        wire = [r["text"] for r in fdb.news_recent(self.db, g, 5)]
        return await P.gen_text(self.bot, self.sys(g, (
            "You are a dramatic TV news anchor. Write ONE ridiculous, obviously-fictional BREAKING NEWS bulletin about this Discord server: "
            "a headline in caps, 2-4 sentences of report, a fake 'eyewitness' quote, and a sign-off. Base it on the chat/news wire, exaggerated "
            "absurdly. Under 150 words. Nothing private, nothing that could read as a real accusation.")),
            ("News wire: " + " | ".join(wire) + "\n" if wire else "") + "Recent chat:\n" + "\n".join(lines[-30:]), 300)

    # ------------------------------------------------------------ wildcard
    @app_commands.command(name="wildcard", description="Degen picks a random interactive experience for the channel.")
    async def wildcard(self, interaction: discord.Interaction):
        if not await P.gate_or_reply(self.bot, interaction):
            return
        g = interaction.guild.id
        picks = ["whatif", "fake_news", "npc", "scenario", "twist"]
        if self.db.cd_remaining(g, 0, "chaos_event", CHAOS_COOLDOWN) <= 0:
            picks.append("chaos")
        court = self.bot.get_cog("Court")
        if court is not None and interaction.channel.id not in court.sessions:
            picks.append("court")
        pick = random.choice(picks)
        if pick == "chaos":
            return await self.run_chaos(interaction)
        if pick == "whatif":
            p = random.choice(WHATIFS)
            return await self.out(interaction, f"🃏 Wildcard: {p}?", await self.make_whatif(interaction, p), BLUE)
        if pick == "fake_news":
            return await self.out(interaction, "🃏 Wildcard: BREAKING (fake) NEWS", await self.make_fake_news(interaction), RED)
        if pick == "npc":
            msg = await self.summon(interaction, random.choice(list(NPCS) + list(STAGE_NPCS)))
            return await interaction.followup.send(f"🃏 Wildcard: a wild NPC appears! {msg}", allowed_mentions=NO_PINGS)
        if pick == "twist":
            return await self.out(interaction, "🃏 Wildcard: PLOT TWIST", await self.make_twist(interaction), RED)
        if pick == "court":
            lines = []
            try:
                async for x in interaction.channel.history(limit=40):
                    if not getattr(x.author, "bot", False) and x.author.id != interaction.user.id and x.author not in lines:
                        lines.append(x.author)
            except Exception:
                pass
            target = random.choice(lines) if lines else interaction.user
            target = interaction.guild.get_member(target.id) or target
            s, err = await court.open_case(None, interaction.channel, interaction.user, target, None,
                                           ["(Wildcard: the court picked this case at random.)"], True, "random")
            return await interaction.followup.send(err or f"🃏 Wildcard: **DEGEN COURT!** Case #{s.case_id} against "
                                                          f"**{discord.utils.escape_markdown(s.defendant.display_name)}** for *{s.charge}*.",
                                                   allowed_mentions=NO_PINGS)
        kind, text = await self.start_story(g, interaction.channel, interaction.user, random.choice(list(KINDS)), "")
        await self.out(interaction, f"🃏 Wildcard scenario: {kind}", (text or "") + "\n\n-# Play with /scenario act", BLUE)


async def setup(bot):
    await bot.add_cog(Scenarios(bot))
