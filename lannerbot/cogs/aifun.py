"""AI-powered fun commands (all go through lannerbot.ai / Groq, share the AI cog's rate gate)."""
import logging

import discord
from discord import app_commands

from .. import ai as ai_client
from .. import memory
from .. import personality
from ..cogs.ai import SAFE_MENTIONS
from ..util import BaseCog, embed, fmt_duration, PURPLE, GOLD, RED, BLUE, GREEN

log = logging.getLogger("lannerbot.aifun")
LAG = "my brain lagged out. try again in a sec 💀"


class AIFun(BaseCog):
    FEATURE = "ai"

    async def run(self, interaction, system, prompt, title, color=PURPLE, users=(), max_tokens=300, header=""):
        """Rate-limit, defer, call the model, send an embed. Returns the text (or None)."""
        g, u = interaction.guild.id, interaction.user.id
        ai = self.bot.get_cog("AI")
        if ai is None:
            return await interaction.response.send_message("My AI brain is offline.", ephemeral=True)
        ok, wait, reason = ai.gate.allow(g, u)
        if not ok:
            msg = (f"Easy, give me **{fmt_duration(wait)}**." if reason == "user"
                   else "Too much AI traffic right now. Try again in a minute.")
            return await interaction.response.send_message(msg, ephemeral=True)
        ai.gate.hit(g, u)
        await interaction.response.defer()
        block = memory.build_block(self.db, g, u, interaction.user.display_name,
                                   [(m.id, m.display_name) for m in users])
        persona = ai_client.normalize_persona(self.db.get_setting(g, "persona", "degen"))
        # `system` is passed as a kind name by callers, or a full prompt for safety
        if system in ("rizz", "cook", "story", "aita", "debate", "brainrot", "fakenews"):
            system = ai_client.system_for(system, persona, freak=ai_client.freak_level(self.db, g))
        elif persona == ai_client.PERSONA_L and system in (ai_client.SYSTEM_RIZZ, ai_client.SYSTEM_COOK,
                                                            ai_client.SYSTEM_STORY, ai_client.SYSTEM_AITA,
                                                            ai_client.SYSTEM_DEBATE, ai_client.SYSTEM_BRAINROT,
                                                            ai_client.SYSTEM_FAKENEWS):
            # callers still passing the degen constant — map back to the L variant
            kind = {ai_client.SYSTEM_RIZZ: "rizz", ai_client.SYSTEM_COOK: "cook", ai_client.SYSTEM_STORY: "story",
                    ai_client.SYSTEM_AITA: "aita", ai_client.SYSTEM_DEBATE: "debate",
                    ai_client.SYSTEM_BRAINROT: "brainrot", ai_client.SYSTEM_FAKENEWS: "fakenews"}[system]
            system = ai_client.system_for(kind, persona, freak=ai_client.freak_level(self.db, g))
        text = await ai.complete([{"role": "user", "content": prompt}], system=system + ("" if "PERSONALITY MODE" in system else personality.mode_block(self.db, g)) + block,
                                 max_tokens=max_tokens)
        if not text:
            await interaction.followup.send(LAG)
            return None
        await interaction.followup.send(embed=embed(title, f"{header}{text}"[:4000], color), allowed_mentions=SAFE_MENTIONS)
        return text

    @app_commands.command(description="Rate someone's rizz (AI) and get a pickup line.")
    async def rizz(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        await self.run(interaction, ai_client.SYSTEM_RIZZ, f"Person: {user.display_name}", f"😏 Rizz check: {user.display_name}",
                       GOLD, [user], 150)

    @app_commands.command(description="Roast battle between two people (AI). Who gets cooked?")
    async def cook(self, interaction: discord.Interaction, a: discord.Member, b: discord.Member):
        if a.id == b.id:
            return await interaction.response.send_message("Pick two different people. Self-cooking isn't a sport.", ephemeral=True)
        await self.run(interaction, ai_client.SYSTEM_COOK, f"A: {a.display_name}\nB: {b.display_name}",
                       f"🔥 {a.display_name} vs {b.display_name}", RED, [a, b], 450)

    @app_commands.command(description="Write a short chaotic story from a prompt (AI).")
    @app_commands.describe(prompt="What's the story about?")
    async def story(self, interaction: discord.Interaction, prompt: app_commands.Range[str, 3, 300]):
        await self.run(interaction, ai_client.SYSTEM_STORY, prompt, "📖 Story time", BLUE, [], 420)

    @app_commands.command(description="Am I The Asshole? Get a verdict (AI).")
    @app_commands.describe(situation="What happened?")
    async def aita(self, interaction: discord.Interaction, situation: app_commands.Range[str, 10, 800]):
        await self.run(interaction, ai_client.SYSTEM_AITA, situation, "⚖️ AITA verdict", GOLD, [], 220,
                       header=f"_{discord.utils.escape_mentions(situation[:300])}_\n\n")

    debate = app_commands.Group(name="debate", description="AI debates: both sides, or JARVIS argues against you.", guild_only=True)

    @debate.command(name="both", description="Degen debates both sides of a topic and picks a winner (AI).")
    async def debate_both(self, interaction: discord.Interaction, topic: app_commands.Range[str, 3, 200]):
        await self.run(interaction, ai_client.SYSTEM_DEBATE, f"Topic: {topic}", f"🎤 Debate: {topic[:200]}", PURPLE, [], 320)

    @debate.command(name="me", description="JARVIS takes the opposite side of YOUR opinion and argues it intelligently (AI).")
    @app_commands.describe(opinion="What you believe, e.g. 'cereal is a soup' or 'pineapple belongs on pizza'",
                           argument="Your opening argument (optional)")
    async def debate_me(self, interaction: discord.Interaction, opinion: app_commands.Range[str, 3, 200],
                        argument: app_commands.Range[str, 0, 600] = ""):
        system = personality.base_system(self.db, interaction.guild.id, (
            "You are in a friendly debate. Take the OPPOSITE side of the user's opinion and argue it intelligently: steelman your side, "
            "rebut their argument point by point if they gave one, use 2-3 sharp arguments with concrete examples, one jab of humor, and end "
            "with a pointed question that challenges them. Under 170 words. Never agree with them, but never get personal. "
            "If the topic is a real-world sensitive issue (politics, religion, tragedies, identity), argue it respectfully and factually."),
            "debate", interaction.user.id)
        prompt = f"{interaction.user.display_name}'s opinion: {opinion}" + (f"\nTheir argument: {argument}" if argument else "")
        await self.run(interaction, system, prompt, f"🥊 Debate me: {opinion[:200]}", RED, [], 380,
                       header=f"**You:** _{discord.utils.escape_mentions(opinion[:200])}_\n**JARVIS (opposing):** ")

    @app_commands.command(description="Translate text into full brainrot (AI).")
    async def brainrot(self, interaction: discord.Interaction, text: app_commands.Range[str, 2, 400]):
        await self.run(interaction, ai_client.SYSTEM_BRAINROT, text, "🧠 Brainrot translation", GREEN, [], 220)

    @app_commands.command(description="Generate a fake breaking-news headline about someone (AI).")
    async def fakenews(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        await self.run(interaction, ai_client.SYSTEM_FAKENEWS, f"Subject: {user.display_name}", "📰 Degen News Network", RED, [user], 200)


async def setup(bot):
    await bot.add_cog(AIFun(bot))
