
def rep(s, old, new, count=1):
    assert old in s, old[:70]
    return s.replace(old, new, count)
p='lannerbot/cogs/imagemaker.py'
s=open(p).read()
s=rep(s,"from .. import imagegen, imgspec\n","from .. import fxgfx, imagegen, imgspec\n")
s=rep(s,'TEMPLATE_CHOICES = [app_commands.Choice(name=n, value=n) for n in imagegen.TEMPLATES]',
 'TEMPLATE_CHOICES = [app_commands.Choice(name=n, value=n) for n in imagegen.TEMPLATES + fxgfx.EFFECTS]\nEFFECT_CHOICES = [app_commands.Choice(name=n, value=n) for n in fxgfx.EFFECTS]\n_SELF_WORDS = re.compile(r"\\b(me|myself)\\b|\\bmy\\s+(avatar|pfp|pic|picture|profile)\\b", re.I)\n'
 'EFFECT_BLURBS = {\n    "banish": "**{n}** has been banished to the shadow realm. (just an image, nobody was kicked)",\n    "deathnote": "**{n}** is in the notebook now. (cartoon only)",\n}')
s=rep(s,'''    async def _reply(self, m, **kw):''','''    # ------------------------------------------------------------ avatar effects (goth, banish, death note ...): image jokes only
    def effect_target(self, guild, author, text, mentions):
        """Who an effect is aimed at: a mentioned member, 'me', or a member named outright. None = nobody (then it's just chat)."""
        bot_id = self.bot.user.id if self.bot.user else None
        users = [u for u in mentions if getattr(u, "id", None) != bot_id and not getattr(u, "bot", False)]
        if users:
            return next((u for u in users if u.id != author.id), users[0])
        if bot_id is not None and any(getattr(u, "id", None) == bot_id for u in mentions) and re.search(
                r"\\b(degen|you|yourself)\\b", text or "", re.I) and not _SELF_WORDS.search(text or ""):
            return self.bot.user                       # aimed at Degen himself: handled as an uno reverse
        if _SELF_WORDS.search(text or ""):
            return author
        for word in re.findall(r"[A-Za-z0-9_.]{3,32}", text or ""):
            u = find_member(guild, word)
            if u is not None and any(str(getattr(u, a, "") or "").casefold() == word.casefold()
                                     for a in ("display_name", "name", "global_name")):
                return u
        return None

    async def make_effect(self, guild, author, who, effect):
        """Render an effect on someone's avatar. Returns (bytes, filename, caption_text). Never kicks/bans/times anyone out."""
        uno = bool(self.bot.user and getattr(who, "id", None) == self.bot.user.id)
        if uno:
            who = author
        name = who.display_name
        av = await self.avatar_bytes(who)
        async with imagegen.render_lock():
            if effect in fxgfx.ANIMATED:
                def work():
                    g = fxgfx.render_gif(effect, av, name)
                    if len(g) > fxgfx.MAX_GIF_BYTES:
                        return fxgfx.final_frame_png(effect, av, name), "png"
                    return g, "gif"
                data, ext = await in_thread(work)
            else:
                data = await in_thread(lambda: imagegen.to_png(fxgfx.render_static(effect, av, name)))
                ext = "png"
        text = EFFECT_BLURBS.get(effect, "").format(n=discord.utils.escape_markdown(name))
        if uno:
            text = ("nice try. uno reverse. " + text).strip()
        return data, f"degen_{effect}.{ext}", text

    async def _reply(self, m, **kw):''')
s=rep(s,'''        g = m.guild
        if g is None or not text or not imgspec.looks_image(text):
            return False
        ok, wait, _reason = self.gate.allow(g.id, m.author.id)''','''        g = m.guild
        if g is None or not text or not imgspec.looks_image(text):
            return False
        effect = imgspec.detect_effect(text)
        who = self.effect_target(g, m.author, imgspec.mentions_to_names(text, []), list(m.mentions or [])) if effect else None
        if effect and who is None:
            return False          # "what is goth music": no target, so it's just chat
        ok, wait, _reason = self.gate.allow(g.id, m.author.id)''')
s=rep(s,'''        try:
            png, spec = await self.make(g, m.author, text, mention_users=list(m.mentions or []))
        except Exception as exc:
            log.error("image make failed: %r", exc)
            png, spec = False, None''','''        fx_result = None
        try:
            if effect:
                fx_result = await self.make_effect(g, m.author, who, effect)
                png, spec = True, None
            else:
                png, spec = await self.make(g, m.author, text, mention_users=list(m.mentions or []))
        except Exception as exc:
            log.error("image make failed: %r", exc)
            png, spec = False, None''')
s=rep(s,'''        if png is None:
            await self._reply(m, content="nah, i'm not making that one.")
        elif png is False:''','''        if fx_result is not None:
            data, fname, note = fx_result
            await self._reply(m, content=note or None, file=discord.File(io.BytesIO(data), filename=fname))
        elif png is None:
            await self._reply(m, content="nah, i'm not making that one.")
        elif png is False:''')
# slash: style may be an effect
s=rep(s,'''        text = prompt.strip()[:400]
        if style and not imgspec.looks_image(text):''','''        text = prompt.strip()[:400]
        effect = style if style in fxgfx.EFFECTS else (imgspec.detect_effect(text) if user is not None else None)
        if effect:
            return await self._slash_effect(interaction, effect, user or interaction.user)
        if style and not imgspec.looks_image(text):''')
s=rep(s,'''    @app_commands.command(description="Make someone a WANTED poster. The reward is their real coin balance.")''','''    async def _slash_effect(self, interaction, effect, who):
        g, u = interaction.guild.id, interaction.user.id
        ok, wait, _r = self.gate.allow(g, u)
        if not ok:
            return await interaction.response.send_message(f"Easy, my paintbrush needs **{int(wait) + 1}s** to dry.", ephemeral=True)
        self.gate.hit(g, u)
        await interaction.response.defer()
        try:
            data, fname, note = await self.make_effect(interaction.guild, interaction.user, who, effect)
        except Exception as exc:
            log.error("effect failed: %r", exc)
            return await interaction.followup.send("My art skills crashed on that one. Try again?", ephemeral=True)
        await interaction.followup.send(content=note or None, file=discord.File(io.BytesIO(data), filename=fname),
                                        allowed_mentions=NO_MENTIONS)

    @app_commands.command(name="fx", description="Avatar effects: goth, banish, death note, jail, king, freeze, burn, ascend (image jokes).")
    @app_commands.describe(effect="Which effect", user="Whose avatar (default: you)")
    @app_commands.choices(effect=EFFECT_CHOICES)
    async def fx_cmd(self, interaction: discord.Interaction, effect: str, user: discord.Member | None = None):
        await self._slash_effect(interaction, effect, user or interaction.user)

    @app_commands.command(description="Make someone a WANTED poster. The reward is their real coin balance.")''')
open(p,'w').write(s)
