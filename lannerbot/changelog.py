"""/update: Degen's in-chat changelog for the big AI update. Overview embed + tab buttons per section (no wall of text)."""
from __future__ import annotations

import discord

VERSION = "Degen v3: Unchained"
SECTIONS = {
    "overview": ("🚀", "Overview", 0xFF4500, [
        ("What dropped", "**27 new AI commands**, live party games, Custom Commands 2.0, Crews & Crew Wars, a Deadpool / Big Terry "
                         "`/freak` rewrite, way better memory, faster free image gen, and an anti-spam fix."),
        ("How to browse", "Hit the buttons below to flip through each section. Everything's free, everything's a bit, nobody actually "
                          "gets punished."),
    ]),
    "ai": ("🧠", "AI Suite (27 cmds)", 0x9B59B6, [
        ("👤 Roast & read people", "`/ai expose` exposure report from real messages · `/ai beef` boxing-doc rivalry · "
                                  "`/ai aura` aura score · `/ai npc` NPC profile · `/ai wanted` wanted poster with their pfp · "
                                  "`/ai allegations` · `/ai downfall` villain downfall · `/ai glaze` · `/ai hater` · "
                                  "`/ai lore` server rep · `/ai prophecy` · `/ai villain` origin story · `/ai documentary` nature doc"),
        ("😂 Just hilarious", "`/ai excuse` · `/ai defense` · `/ai translation` corporate / medieval / villain · "
                             "`/ai delusion` delusion meter · `/ai obituary` (or a funeral for dead chat) · `/ai courtroom` · "
                             "`/ai crashout` · `/ai canon` lore council (mods stamp it) · `/ai vibe` server voice"),
        ("🏆 Group rankings", "`/ai ranking` ranks 2-5 people · `/ai tierlist` S-F tier list card"),
        ("🎮 /ai live games", "`faceoff` stat matchup + crowd vote · `interrogation` 3 questions → verdict · `hotseat` crowd "
                             "asks, AI picks the best answer · `reunion` reality-show drama · `roastbattle` · `awards` Wrapped card"),
        ("🖱️ Right-click", "Any message → Apps → **Roast This** or **Freaky Rewrite**"),
    ]),
    "custom": ("🛠️", "Custom Cmds & Crews", 0x3498DB, [
        ("⚙️ Custom Commands 2.0", "`/cmd create`, `create_ai` (full AI characters), RNG chaos with `{random:1-100}` / `{choice:a|b}`, "
                                  "run them as `!name` triggers, `/cmd top` leaderboard. `/cmd starterpack` drops `!terry` `!deadpool` "
                                  "`!hype` `!cooked` `!simp` `!yap`."),
        ("🏴 Crews & Crew Wars", "`/crew create/join/invite` with banners, weekly `/crew war` scoreboard + AI war recap, "
                                "`/crew quests` daily quests for coins and war points."),
        ("😈 /freak overhaul", "Levels 2-4 are now Deadpool → full Deadpool → **Big Terry**: loud third-person swagger, catchphrases, "
                              "snack-pun nicknames, punchline wordplay. Never random weirdness, hard lines intact."),
    ]),
    "memory": ("🧩", "Memory, Images & Fixes", 0x1ABC9C, [
        ("🧠 Recall & memory", "Rolling chat archive per server (now up to **100,000** messages), cross-channel recall in pings, `/ask`, roasts and the "
                              "AI suite, `/memory search`, faster auto-memory. Opt-out wipes you; bots and personal info are skipped."),
        ("🎨 Image gen", "Groq prompt polisher, 8 styles (anime, cinematic, comic, gta, oil painting, pixel, deep fried, auto), "
                        "**Reroll / Style** buttons, faster 1024px FLUX.1-schnell and FLUX.1-Kontext pfp edits."),
        ("🔎 JARVIS", "`/jarvis investigate` works on any topic now, with chat evidence."),
        ("🗂️ NEW: /thefiles", "`/thefiles target:@someone [topic]` drops a declassified dossier of the **craziest real things** "
                            "they've ever said: verbatim quotes with #channel, date and a **jump** link, plus my commentary. "
                            "🔍 **Dig Deeper** pulls more. Only real messages, only channels you can read."),
        ("📚 NEW: Full-History Server Scanner", "I now index **every** readable channel's whole history in the background (up to "
                                               "**100,000** messages per server), so `/ai` bits, `/jarvis investigate`, `/roast`, `/ask` and "
                                               "`/thefiles` pull from a person's **entire** chat history, not just recent messages. "
                                               "Admins: `/memory backfill` shows progress or starts a scan. Opt-outs, bots and personal info skipped."),
        ("🤫 Anti-spam", "Dead-chat revival posts **once** per quiet stretch and waits for a real person; AFK notices have a cooldown; "
                        "the daily gazette skips empty rooms. No more Degen talking to himself."),
    ]),
}
ORDER = ("overview", "ai", "custom", "memory")


def section_embed(key, requester=None):
    emoji, label, color, fields = SECTIONS[key]
    e = discord.Embed(title=f"{emoji} {VERSION} — {label}", color=color)
    if key == "overview":
        e.description = "Big update just landed. Here's everything I can do now 👇"
    for name, value in fields:
        e.add_field(name=name, value=value[:1024], inline=False)
    pos = ORDER.index(key) + 1
    e.set_footer(text=f"Page {pos}/{len(ORDER)} · tap a button to switch" + (f" · for {requester}" if requester else ""))
    return e


class UpdateView(discord.ui.View):
    def __init__(self, timeout=600):
        super().__init__(timeout=timeout)
        self.current = "overview"
        self.message = None
        for key in ORDER:
            emoji, label, _c, _f = SECTIONS[key]
            b = discord.ui.Button(label=label, emoji=emoji, custom_id=f"degen_update:{key}",
                                  style=discord.ButtonStyle.primary if key == "overview" else discord.ButtonStyle.secondary)
            b.callback = self._make_cb(key)
            self.add_item(b)

    def _make_cb(self, key):
        async def cb(interaction: discord.Interaction):
            await self.show(interaction, key)
        return cb

    async def show(self, interaction, key):
        self.current = key
        for item in self.children:
            item.style = discord.ButtonStyle.primary if item.custom_id == f"degen_update:{key}" else discord.ButtonStyle.secondary
        await interaction.response.edit_message(embed=section_embed(key), view=self)

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass
