
def rep(s, old, new, count=1):
    assert old in s, old[:60]
    return s.replace(old, new, count)
p='lannerbot/cogs/ai.py'
s=open(p).read()
s=rep(s, '''            f"Freak meter: **{lvl} ({ai_client.FREAK_NAMES[lvl]})**\\n{scale}\\n"
            "Admins change it with `freak set`. Crude meme banter only, at every level.", ephemeral=True)
''', '''            f"Freak meter: **{lvl} ({ai_client.FREAK_NAMES[lvl]})**\\n{scale}\\n"
            + (f"When I talk to you it's **{mine} ({ai_client.FREAK_NAMES[mine]})** (your own `/freak me` pick).\\n" if mine != lvl else "")
            + "Admins change the server level with `freak set`; anyone can set their own with `freak me`. "
            "Crude meme banter only, at every level.", ephemeral=True)

    @freak.command(name="me", description="Set YOUR own freak level for when Degen talks to you.")
    @app_commands.describe(level="0 off ... 4 big terry, or follow the server")
    @app_commands.choices(level=[
        app_commands.Choice(name="follow the server", value=-1), app_commands.Choice(name="0 - off", value=0),
        app_commands.Choice(name="1 - mild", value=1), app_commands.Choice(name="2 - freaky", value=2),
        app_commands.Choice(name="3 - max", value=3), app_commands.Choice(name="4 - big terry (unhinged)", value=4),
    ])
    async def freak_me(self, interaction: discord.Interaction, level: int):
        g, u = interaction.guild.id, interaction.user.id
        key = ai_client.freak_user_key(u)
        server = ai_client.freak_level(self.db, g)
        if level < 0:
            self.db.set_setting(g, key, "")
            return await interaction.response.send_message(
                f"Okay, I'll follow the server setting (**{server} ({ai_client.FREAK_NAMES[server]})**) when I talk to you.", ephemeral=True)
        lvl = ai_client.clamp_freak(level)
        self.db.set_setting(g, key, str(lvl))
        note = ""
        if server == 0 and lvl > 0:
            note = " (An admin has the server meter at 0, so it stays off here until they raise it.)"
        await interaction.response.send_message(
            f"Saved: when I talk to **you** the freak meter is **{lvl} ({ai_client.FREAK_NAMES[lvl]})**.{note}", ephemeral=True)
''')
s=rep(s, '''    # ---- addressed-to-Degen detection''', '''    # ---- /recap: what did I miss
    @app_commands.command(description="Degen recaps the recent chat in this channel.")
    @app_commands.describe(messages="How many recent messages to read (10-60, default 40)")
    async def recap(self, interaction: discord.Interaction, messages: app_commands.Range[int, 10, 60] = 40):
        g, u = interaction.guild.id, interaction.user.id
        if not feature_on(self.db, g, "ai"):
            return await interaction.response.send_message("My AI is switched off in this server.", ephemeral=True)
        ok, wait, reason = self.gate.allow(g, u)
        if not ok:
            return await interaction.response.send_message(
                f"Easy, give me **{fmt_duration(wait)}**." if reason == "user" else "Too many requests at once. Try again in a minute.",
                ephemeral=True)
        await interaction.response.defer()
        self.gate.hit(g, u)
        try:
            recent = [x async for x in interaction.channel.history(limit=messages)]
        except Exception as exc:
            log.info("recap history unavailable (%s)", type(exc).__name__)
            return await interaction.followup.send(
                "I can't read this channel's history. Give me **Read Message History** here and try again.", ephemeral=True)
        recent.reverse()
        rows = [l for l in (chatctx.line_for(x, self.bot.user.id, 200) for x in recent) if l]
        kept, used = [], 0
        for line in reversed(rows):
            used += len(line)
            if used > 5200 and kept:
                break
            kept.append(line)
        kept.reverse()
        if len(kept) < 3:
            return await interaction.followup.send("Barely anything to recap here. Go say something first.")
        persona = self.persona_of(g)
        system = ai_client.SYSTEM_L_RECAP if persona == ai_client.PERSONA_L else ai_client.SYSTEM_RECAP
        text = await self.complete([{"role": "user", "content": "Chat log, oldest first:\\n" + "\\n".join(kept)}],
                                   system=system, max_tokens=320)
        if not text:
            text = self.down_line()
        await interaction.followup.send(text, allowed_mentions=SAFE_MENTIONS)

    # ---- addressed-to-Degen detection''')
open(p,'w').write(s)
