
def rep(s, old, new, count=1):
    assert old in s, old[:70]
    return s.replace(old, new, count)
p='lannerbot/cogs/ai.py'
s=open(p).read()
s=rep(s,"from .. import chatctx\n","from .. import chatctx\nfrom .. import owner as owner_mod\n")
s=rep(s,'''        if context:
            system += context
        text = await self.complete(messages, system=system, max_tokens=180)''','''        is_owner = bool(user_id is not None and user_id in owner_mod.owner_ids(self.db))
        system += owner_mod.prompt_block(is_owner)
        if is_owner and guild_id is not None:
            seen = getattr(self, "_owner_mem", None)
            if seen is None:
                seen = self._owner_mem = set()
            if guild_id not in seen:
                try:
                    owner_mod.ensure_memory(self.db, guild_id, user_id)
                    seen.add(guild_id)
                except Exception as exc:
                    log.warning("owner memory failed: %s", type(exc).__name__)
        if context:
            system += context
        text = await self.complete(messages, system=system, max_tokens=180)''')
# freak set: owner too
s=rep(s,'''        try:
            return bool(await self.bot.is_owner(u))
        except Exception:
            return False''','''        if owner_mod.is_owner_user(self.db, u):
            return True
        try:
            return bool(await self.bot.is_owner(u))
        except Exception:
            return False''')
# pin the owner id as soon as he speaks (message path + /ask)
s=rep(s,'''        user_text = re.sub(r"<@&\\d+>", "", strip_mention(m.content, bot_id)).strip()''','''        owner_mod.is_owner_user(self.db, m.author)      # pins cyber4.0's id the first time they speak
        user_text = re.sub(r"<@&\\d+>", "", strip_mention(m.content, bot_id)).strip()''')
s=rep(s,'''        await interaction.response.defer()
        self.gate.hit(g, u)
        text = await self.chat_reply(interaction.channel_id''','''        await interaction.response.defer()
        self.gate.hit(g, u)
        owner_mod.is_owner_user(self.db, interaction.user)
        text = await self.chat_reply(interaction.channel_id''')
open(p,'w').write(s)
p='lannerbot/cogs/jarvis.py'
s=open(p).read()
s=rep(s,'''    async def is_bot_owner(self, user):
        try:''','''    async def is_bot_owner(self, user):
        from .. import owner as owner_mod
        if owner_mod.is_owner_user(self.db, user):
            return True
        try:''')
open(p,'w').write(s)
