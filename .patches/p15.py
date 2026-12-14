
p='lannerbot/cogs/stage.py'
s=open(p).read()
old='''        for label, key in specs:
            async def cb(interaction: discord.Interaction, member: discord.Member, _key=key):
                await self.context_action(interaction, member, _key)
            menu = app_commands.ContextMenu(name=label, callback=cb)
            self.bot.tree.add_command(menu)
            self.ctx_menus.append(menu)'''
assert old in s
s=s.replace(old,'''        for label, key in specs:
            menu = app_commands.ContextMenu(name=label, callback=self._menu_callback(key))
            self.bot.tree.add_command(menu)
            self.ctx_menus.append(menu)''')
old2='''    async def cog_unload(self):
        self.gazette_loop.cancel()'''
assert old2 in s
s=s.replace(old2,'''    def _menu_callback(self, key):
        async def cb(interaction: discord.Interaction, member: discord.Member):
            await self.context_action(interaction, member, key)
        return cb

    async def cog_unload(self):
        self.gazette_loop.cancel()''')
open(p,'w').write(s)
