
def rep(s, old, new, count=1):
    assert old in s, old[:60]
    return s.replace(old, new, count)
p='lannerbot/cogs/memory.py'
s=open(p).read()
s=rep(s, '''                     + (" ✍️" if r["source"] == "manual" else "") for i, r in enumerate(rows))''', '''                     + (" ✍️" if r["source"] == "manual" else " 🔥" if r["source"] == "roast" else "") for i, r in enumerate(rows))''')
s=rep(s, '''format_facts(rows) + "\\n\\n✍️ = told to me on purpose", PURPLE),''', '''format_facts(rows) + "\\n\\n✍️ = told to me on purpose, 🔥 = a roast I remember\\n"
            "Remove one with `/memory forget number:N`, or all of yours with `/memory forget`.", PURPLE),''')
# alias: /memory show
s=rep(s, '''    @memory.command(name="lore", description="See Degen's server-wide lore notes.")''', '''    @memory.command(name="show", description="Same as view: see what Degen remembers about you (or someone else).")
    @app_commands.describe(user="Whose memories (default: you)")
    async def show(self, interaction: discord.Interaction, user: discord.Member | None = None):
        await self.view.callback(self, interaction, user)

    @memory.command(name="lore", description="See Degen's server-wide lore notes.")''')
old_forget = s[s.index('    @memory.command(name="forget"'):s.index('    @memory.command(name="wipe"')]
new_forget = '''    @memory.command(name="forget", description="Forget one thing (by number) or everything Degen remembers about YOU.")
    @app_commands.describe(number="The number from /memory show (leave empty to forget everything about you)",
                           user="(Admins) forget things about someone else instead")
    async def forget(self, interaction: discord.Interaction, number: app_commands.Range[int, 1, 200] | None = None,
                     user: discord.Member | None = None):
        g = interaction.guild.id
        target = user or interaction.user
        if target.id != interaction.user.id and not self._is_admin(interaction):
            return await interaction.response.send_message(
                "You can only make me forget your own stuff. Admins need **Manage Server** for other people.", ephemeral=True)
        if number is None:
            n = self.db.mem_clear(g, target.id)
            who = "you" if target.id == interaction.user.id else target.display_name
            return await interaction.response.send_message(
                f"🧽 Wiped **{n}** memor{'y' if n == 1 else 'ies'} about {who}. Who are you again?" if n else "I had nothing on you anyway.",
                ephemeral=True)
        rows = self.db.mem_list(g, target.id)
        if number > len(rows):
            return await interaction.response.send_message(f"There's no #{number}. Check `/memory show`.", ephemeral=True)
        row = rows[number - 1]
        self.db.mem_delete(g, target.id, row["id"])
        await interaction.response.send_message(
            f"🧽 Forgot: *{discord.utils.escape_mentions(row['fact'])}*", ephemeral=True, allowed_mentions=NO_PINGS)

    @staticmethod
    def _is_admin(interaction):
        perms = getattr(interaction.user, "guild_permissions", None)
        return bool(getattr(perms, "manage_guild", False) or getattr(perms, "administrator", False))

    @memory.command(name="unlore", description="(Admin) Remove one server lore note by its number.")
    @app_commands.default_permissions(manage_guild=True)
    @perm
    async def unlore(self, interaction: discord.Interaction, number: app_commands.Range[int, 1, 100]):
        rows = self.db.mem_list(interaction.guild.id, mem.LORE_ID)
        if number > len(rows):
            return await interaction.response.send_message(f"There's no lore #{number}.", ephemeral=True)
        self.db.mem_delete(interaction.guild.id, mem.LORE_ID, rows[number - 1]["id"])
        await interaction.response.send_message("📜 Removed that lore note.", ephemeral=True)

'''
s=s.replace(old_forget,new_forget)
open(p,'w').write(s)
