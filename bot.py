"""Tomatoboard: author-approved, reaction-driven Discord boards."""
import asyncio
import logging
import os
import json
import random
from dataclasses import replace
from pathlib import Path
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv
from engine import Settings, settings_valid, vote_score, should_post, parse_message, passes_filter, tier_color
from storage import Store

load_dotenv()
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("tomatoboard")
path = Path(os.getenv("DATABASE_PATH", "data/tomatoes.sqlite3"))
path.parent.mkdir(parents=True, exist_ok=True)
store = Store(path)
intents = discord.Intents.default()
intents.message_content = True
intents.reactions = True
NO_MENTIONS = discord.AllowedMentions.none()
lock = asyncio.Lock()

class TomatoBot(commands.Bot):
    async def setup_hook(self):
        guild = os.getenv("TEST_GUILD_ID")
        if guild:
            target = discord.Object(id=int(guild))
            self.tree.copy_global_to(guild=target)
            await self.tree.sync(guild=target)
        else:
            await self.tree.sync()

bot = TomatoBot(command_prefix=commands.when_mentioned, intents=intents,
                allowed_mentions=NO_MENTIONS)
boards = app_commands.Group(name="tomatoboard", description="Manage tomato reaction boards", guild_only=True)
settings = app_commands.Group(name="settings", description="Board configuration", guild_only=True)
edit = app_commands.Group(name="edit", description="Edit board settings", parent=settings)
overrides = app_commands.Group(name="overrides", description="Channel-specific settings", guild_only=True)
entries = app_commands.Group(name="tomato", description="Submit and manage entries", guild_only=True)
for group in (boards, settings, overrides, entries):
    bot.tree.add_command(group)

async def reply(i, text):
    if i.response.is_done():
        await i.followup.send(text, ephemeral=True, allowed_mentions=NO_MENTIONS)
    else:
        await i.response.send_message(text, ephemeral=True, allowed_mentions=NO_MENTIONS)

def public_channel(channel):
    return (isinstance(channel, discord.TextChannel) and not channel.is_nsfw()
            and channel.permissions_for(channel.guild.default_role).view_channel
            and channel.permissions_for(channel.guild.default_role).read_message_history
            and not any(not overwrite.view_channel is None and overwrite.view_channel is False
                        for overwrite in channel.overwrites.values()))

async def get_message(guild, channel, message):
    target = guild.get_channel(channel)
    if not isinstance(target, discord.TextChannel):
        return None
    try:
        return await target.fetch_message(message)
    except discord.NotFound:
        return None

async def remove_post(guild, row):
    if row["post"]:
        post = await get_message(guild,row["destination"],row["post"])
        if post:
            await post.delete()
    store.execute("UPDATE entries SET post=NULL,destination=NULL WHERE guild=? AND board=? AND message=?",
                  (row["guild"],row["board"],row["message"]))

async def purge(guild, row):
    await remove_post(guild,row)
    store.execute("DELETE FROM entries WHERE guild=? AND board=? AND message=?",
                  (row["guild"],row["board"],row["message"]))

def render(message, config, score):
    text = discord.utils.escape_mentions(message.content or "")[:3900]
    embed = discord.Embed(description=text or "(attachment)", color=tier_color(config,score),
                          timestamp=message.created_at)
    embed.set_author(name=message.author.display_name, icon_url=message.author.display_avatar.url)
    if config.media:
        for attachment in message.attachments[:4]:
            if attachment.content_type and attachment.content_type.startswith("image/") and not attachment.is_spoiler() and not embed.image.url:
                embed.set_image(url=attachment.url)
            elif not attachment.is_spoiler():
                embed.add_field(name="Attachment", value=attachment.url[:1024], inline=False)
    embed.set_footer(text="Author-approved • Tomatoboard")
    view = discord.ui.View()
    view.add_item(discord.ui.Button(label="Original message", url=message.jump_url))
    return dict(content=f"{config.emoji} **{score}** | {message.channel.mention}",
                embed=embed, view=view, allowed_mentions=NO_MENTIONS)

async def collect(message, config):
    positive, negative = set(), set()
    for reaction in message.reactions:
        emoji = str(reaction.emoji)
        if emoji not in (config.emoji,config.counter_emoji):
            continue
        target = positive if emoji == config.emoji else negative
        async for user in reaction.users():
            if not user.bot:
                target.add(user.id)
    return positive,negative

async def reconcile(guild,row):
    config = store.get(guild.id,row["board"],row["source"])
    message = await get_message(guild,row["source"],row["message"])
    destination = guild.get_channel(config.destination)
    if (not message or not public_channel(message.channel) or not public_channel(destination)
        or destination.id == row["source"] or not store.allowed(guild.id,row["board"],row["source"])):
        await purge(guild,row)
        return
    if not config.enabled or not passes_filter(config,message.content,bool(message.attachments)):
        await remove_post(guild,row)
        return
    if (discord.utils.utcnow()-message.created_at).total_seconds() > config.max_age_hours*3600 and not row["post"]:
        return
    if row["frozen"]:
        return
    post = await get_message(guild,row["destination"],row["post"]) if row["post"] else None
    if row["post"] and not post:
        # A moderator deleted the copy: do not recreate it.
        await purge(guild,row)
        return
    yes,no = await collect(message,config)
    if post and config.mirror_votes:
        y,n = await collect(post,config)
        yes |= y
        no |= n
    score = vote_score(yes,no,row["author"])
    store.execute("UPDATE entries SET score=? WHERE guild=? AND board=? AND message=?",
                  (score,guild.id,row["board"],row["message"]))
    if not should_post(score,bool(post),config,bool(row["locked"])):
        if post:
            await remove_post(guild,row)
        return
    if post and post.channel.id != destination.id:
        await remove_post(guild,row)
        post = None
    payload = render(message,config,score)
    if post:
        await post.edit(**payload)
    else:
        post = await destination.send(**payload)
        store.execute("UPDATE entries SET post=?,destination=? WHERE guild=? AND board=? AND message=?",
                      (post.id,destination.id,guild.id,row["board"],row["message"]))
        if config.mirror_votes:
            try:
                await post.add_reaction(config.emoji)
                if config.counter_emoji:
                    await post.add_reaction(config.counter_emoji)
            except discord.HTTPException:
                log.warning("Unable to add voting reactions")

async def reconcile_event(guild_id,message_id):
    guild=bot.get_guild(guild_id)
    if not guild:
        return
    async with lock:
        for row in store.entries(guild_id,message_id):
            try:
                await reconcile(guild,row)
            except (discord.HTTPException,ValueError):
                log.exception("Reconciliation failed for %s",message_id)

@bot.event
async def on_raw_reaction_add(payload):
    if payload.guild_id and payload.user_id != bot.user.id:
        await reconcile_event(payload.guild_id,payload.message_id)

@bot.event
async def on_raw_reaction_remove(payload):
    if payload.guild_id and payload.user_id != bot.user.id:
        await reconcile_event(payload.guild_id,payload.message_id)

@bot.event
async def on_raw_reaction_clear(payload):
    if payload.guild_id:
        await reconcile_event(payload.guild_id,payload.message_id)

@bot.event
async def on_raw_reaction_clear_emoji(payload):
    if payload.guild_id:
        await reconcile_event(payload.guild_id,payload.message_id)

@bot.event
async def on_raw_message_edit(payload):
    if not payload.guild_id:
        return
    # Edits to the original revoke approval; the author can submit again.
    if "content" not in payload.data and "attachments" not in payload.data:
        return
    guild=bot.get_guild(payload.guild_id)
    if guild:
        async with lock:
            for row in store.entries(guild.id,payload.message_id):
                if row["message"] == payload.message_id:
                    await purge(guild,row)

@bot.event
async def on_raw_message_delete(payload):
    guild=bot.get_guild(payload.guild_id) if payload.guild_id else None
    if guild:
        async with lock:
            for row in store.entries(guild.id,payload.message_id):
                await purge(guild,row)

@bot.event
async def on_raw_bulk_message_delete(payload):
    for message_id in payload.message_ids:
        guild=bot.get_guild(payload.guild_id) if payload.guild_id else None
        if guild:
            async with lock:
                for row in store.entries(guild.id,message_id):
                    await purge(guild,row)

@bot.event
async def on_guild_channel_delete(channel):
    async with lock:
        for row in store.rows("SELECT * FROM entries WHERE guild=? AND (source=? OR destination=?)",
                              (channel.guild.id,channel.id,channel.id)):
            try:
                await purge(channel.guild,row)
            except discord.HTTPException:
                log.exception("Could not remove entry after channel deletion")

@bot.event
async def on_guild_channel_update(before,after):
    if not public_channel(after):
        async with lock:
            for row in store.rows("SELECT * FROM entries WHERE guild=? AND (source=? OR destination=?)",
                                  (after.guild.id,after.id,after.id)):
                await purge(after.guild,row)

@boards.command(name="create",description="Create a named tomato board")
@app_commands.checks.has_permissions(manage_guild=True)
async def create(i:discord.Interaction,name:str,channel:discord.TextChannel,required:app_commands.Range[int,2,100]=3):
    if not public_channel(channel) or not 1 <= len(name) <= 32:
        raise ValueError("Choose a public, non-age-restricted channel and a 1–32 character name.")
    async with lock:
        if store.rows("SELECT 1 FROM boards WHERE guild=? AND name=?",(i.guild_id,name)):
            raise ValueError("Board already exists.")
        store.save(i.guild_id,name,Settings(channel.id,required=required))
    await reply(i,f"Created {name} in {channel.mention}. Allow a source channel next.")

@bot.tree.command(name="setup",description="Create the default tomato board")
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_guild=True)
async def setup(i:discord.Interaction,channel:discord.TextChannel,source:discord.TextChannel,
                required:app_commands.Range[int,2,100]=3):
    if not public_channel(channel) or not public_channel(source) or channel.id==source.id:
        raise ValueError("Choose two distinct public, non-age-restricted channels.")
    async with lock:
        if store.rows("SELECT 1 FROM boards WHERE guild=? AND name='main'",(i.guild_id,)):
            raise ValueError("Main already exists; use /settings edit main.")
        store.save(i.guild_id,"main",Settings(channel.id,required=required))
        store.execute("INSERT OR IGNORE INTO sources VALUES(?,?,?)",(i.guild_id,"main",source.id))
    await reply(i,"🍅 Board ready. Authors can use /tomato submit on their own messages.")

@boards.command(name="allow",description="Enable an eligible source channel")
@app_commands.checks.has_permissions(manage_guild=True)
async def allow(i:discord.Interaction,board:str,channel:discord.TextChannel):
    config=store.get(i.guild_id,board)
    if not public_channel(channel) or config.destination==channel.id:
        raise ValueError("Source must be a distinct public channel.")
    store.execute("INSERT OR IGNORE INTO sources VALUES(?,?,?)",(i.guild_id,board,channel.id))
    await reply(i,f"Enabled {channel.mention}.")

@boards.command(name="block",description="Disable a source and withdraw its entries")
@app_commands.checks.has_permissions(manage_guild=True)
async def block(i:discord.Interaction,board:str,channel:discord.TextChannel):
    await i.response.defer(ephemeral=True)
    async with lock:
        store.execute("DELETE FROM sources WHERE guild=? AND board=? AND channel=?",(i.guild_id,board,channel.id))
        for row in store.rows("SELECT * FROM entries WHERE guild=? AND board=? AND source=?",(i.guild_id,board,channel.id)):
            await purge(i.guild,row)
    await reply(i,"Source disabled.")

@boards.command(name="delete",description="Delete a board and its copies")
@app_commands.checks.has_permissions(manage_guild=True)
async def delete_board(i:discord.Interaction,board:str,confirm:bool=False):
    if not confirm:
        raise ValueError("Set confirm to True to delete this board.")
    await i.response.defer(ephemeral=True)
    async with lock:
        store.get(i.guild_id,board)
        for row in store.rows("SELECT * FROM entries WHERE guild=? AND board=?",(i.guild_id,board)):
            await purge(i.guild,row)
        for table in ("sources","overrides"):
            store.execute(f"DELETE FROM {table} WHERE guild=? AND board=?",(i.guild_id,board))
        store.execute("DELETE FROM boards WHERE guild=? AND name=?",(i.guild_id,board))
    await reply(i,"Board deleted.")

@boards.command(name="list",description="List configured boards")
async def list_boards(i:discord.Interaction):
    rows=store.rows("SELECT name,config FROM boards WHERE guild=?",(i.guild_id,))
    await reply(i,("\n".join(f"🍅 {r['name']} → <#{json.loads(r['config'])['destination']}>" for r in rows) or "No boards.")[:1900])

@settings.command(name="view",description="Show effective board settings")
async def view_settings(i:discord.Interaction,board:str="main",channel:discord.TextChannel=None):
    s=store.get(i.guild_id,board,channel.id if channel else None)
    await reply(i,f"Destination: <#{s.destination}>\nRequired: {s.required}\nRemove at: {s.remove_at}\nEmoji: {s.emoji}\nCounter: {s.counter_emoji or 'none'}\nColor: #{s.color:06x}\nEnabled: {s.enabled}\nMirror votes: {s.mirror_votes}\nMax age: {s.max_age_hours}h\nMedia: {s.media}\nLength: {s.min_length}–{s.max_length}\nRequire attachment: {s.require_media}\nExcluded terms configured: {bool(s.excluded_terms)}\nColor tiers: {s.tiers or 'none'}")

@edit.command(name="main",description="Change threshold, emoji, or destination")
@app_commands.checks.has_permissions(manage_guild=True)
async def edit_main(i:discord.Interaction,board:str="main",required_tomatoes:app_commands.Range[int,2,100]=None,
                    remove_at:app_commands.Range[int,0,99]=None,emoji:str=None,counter_emoji:str=None,
                    channel:discord.TextChannel=None,enabled:bool=None):
    if channel and not public_channel(channel):
        raise ValueError("Choose a public destination.")
    if emoji is not None and len(emoji)>100:
        raise ValueError("Invalid emoji.")
    patch=dict(required=required_tomatoes,remove_at=remove_at,emoji=emoji,counter_emoji=counter_emoji,
               destination=channel.id if channel else None,enabled=enabled)
    await change(i,board,patch)

@edit.command(name="appearance",description="Change embed appearance")
@app_commands.checks.has_permissions(manage_guild=True)
async def appearance(i:discord.Interaction,board:str="main",color:str=None,media:bool=None):
    await change(i,board,dict(color=int(color.lstrip("#"),16) if color else None,media=media))

@edit.command(name="filters",description="Set content length, attachment and excluded-term filters")
@app_commands.checks.has_permissions(manage_guild=True)
async def filters(i:discord.Interaction,board:str="main",min_length:app_commands.Range[int,0,4000]=None,
                  max_length:app_commands.Range[int,0,4000]=None,require_media:bool=None,excluded_terms:str=None):
    await change(i,board,dict(min_length=min_length,max_length=max_length,require_media=require_media,excluded_terms=excluded_terms))

@edit.command(name="tiers",description="Set score-based embed colors (5:#e74c3c,10:#a93226)")
@app_commands.checks.has_permissions(manage_guild=True)
async def tiers(i:discord.Interaction,colors:str,board:str="main"):
    await change(i,board,dict(tiers=colors))

@edit.command(name="advanced",description="Change reaction mirroring or eligibility age")
@app_commands.checks.has_permissions(manage_guild=True)
async def advanced(i:discord.Interaction,board:str="main",mirror_votes:bool=None,max_age_hours:app_commands.Range[int,1,8760]=None):
    await change(i,board,dict(mirror_votes=mirror_votes,max_age_hours=max_age_hours))

async def change(i,board,patch):
    await i.response.defer(ephemeral=True)
    async with lock:
        s=settings_valid(replace(store.get(i.guild_id,board),**{k:v for k,v in patch.items() if v is not None}))
        for row in store.rows("SELECT patch FROM overrides WHERE guild=? AND board=?",(i.guild_id,board)):
            settings_valid(replace(s,**json.loads(row["patch"])))
        store.save(i.guild_id,board,s)
        for row in store.rows("SELECT * FROM entries WHERE guild=? AND board=?",(i.guild_id,board)):
            await reconcile(i.guild,row)
    await reply(i,"Settings saved.")

@overrides.command(name="channel",description="Set a source-specific threshold or destination")
@app_commands.checks.has_permissions(manage_guild=True)
async def override_channel(i:discord.Interaction,board:str,source:discord.TextChannel,
                           required:app_commands.Range[int,2,100]=None,
                           remove_at:app_commands.Range[int,0,99]=None,destination:discord.TextChannel=None):
    if not store.allowed(i.guild_id,board,source.id):
        raise ValueError("Allow this source first.")
    if destination and (not public_channel(destination) or destination.id==source.id):
        raise ValueError("Choose a distinct public destination.")
    await i.response.defer(ephemeral=True)
    async with lock:
        existing=store.rows("SELECT patch FROM overrides WHERE guild=? AND board=? AND channel=?",(i.guild_id,board,source.id))
        patch=json.loads(existing[0]["patch"]) if existing else {}
        patch.update({k:v for k,v in dict(required=required,remove_at=remove_at,destination=destination.id if destination else None).items() if v is not None})
        settings_valid(replace(store.get(i.guild_id,board),**patch))
        store.execute("INSERT OR REPLACE INTO overrides VALUES(?,?,?,?)",(i.guild_id,board,source.id,json.dumps(patch)))
        for row in store.rows("SELECT * FROM entries WHERE guild=? AND board=? AND source=?",(i.guild_id,board,source.id)):
            await reconcile(i.guild,row)
    await reply(i,"Override saved.")

@overrides.command(name="reset",description="Restore inherited channel settings")
@app_commands.checks.has_permissions(manage_guild=True)
async def override_reset(i:discord.Interaction,board:str,source:discord.TextChannel):
    await i.response.defer(ephemeral=True)
    async with lock:
        store.execute("DELETE FROM overrides WHERE guild=? AND board=? AND channel=?",(i.guild_id,board,source.id))
        for row in store.rows("SELECT * FROM entries WHERE guild=? AND board=? AND source=?",(i.guild_id,board,source.id)):
            await reconcile(i.guild,row)
    await reply(i,"Override reset.")

async def submit_message(i,message,board):
    if message.author.id!=i.user.id or message.author.bot:
        raise ValueError("Only the original author can submit their message.")
    if not public_channel(message.channel) or not store.allowed(i.guild_id,board,message.channel.id):
        raise ValueError("This source is not enabled.")
    config=store.get(i.guild_id,board,message.channel.id)
    if not config.enabled or not public_channel(i.guild.get_channel(config.destination)) or config.destination==message.channel.id:
        raise ValueError("Board is unavailable.")
    if not passes_filter(config,message.content,bool(message.attachments)):
        raise ValueError("Message does not meet this board's filters.")
    if (discord.utils.utcnow()-message.created_at).total_seconds()>config.max_age_hours*3600:
        raise ValueError("Message is too old.")
    async with lock:
        store.execute("INSERT OR IGNORE INTO entries(guild,board,source,message,author) VALUES(?,?,?,?,?)",
                      (i.guild_id,board,message.channel.id,message.id,i.user.id))
        await reconcile(i.guild,store.entry(i.guild_id,board,message.id))
        try:
            await message.add_reaction(config.emoji)
            if config.counter_emoji:
                await message.add_reaction(config.counter_emoji)
        except discord.HTTPException:
            log.warning("Could not seed reactions")
    await reply(i,"🍅 Submitted. You can withdraw at any time using /tomato withdraw.")

@entries.command(name="submit",description="Approve your own message for tomato voting")
async def submit(i:discord.Interaction,message_link:str,board:str="main"):
    await i.response.defer(ephemeral=True)
    channel,message_id=parse_message(message_link,i.guild_id)
    message=await get_message(i.guild,channel,message_id)
    if not message:
        raise ValueError("Message unavailable.")
    await submit_message(i,message,board)

@bot.tree.context_menu(name="Submit my take")
@app_commands.guild_only()
async def context_submit(i:discord.Interaction,message:discord.Message):
    await i.response.defer(ephemeral=True)
    await submit_message(i,message,"main")

@entries.command(name="withdraw",description="Withdraw your own message from every board")
async def withdraw(i:discord.Interaction,message_link:str):
    await i.response.defer(ephemeral=True)
    _,message_id=parse_message(message_link,i.guild_id)
    async with lock:
        for row in store.entries(i.guild_id,message_id):
            if row["author"]==i.user.id:
                await purge(i.guild,row)
    await reply(i,"Your matching submissions have been withdrawn.")

@entries.command(name="optout",description="Withdraw all your submissions from this server")
async def optout(i:discord.Interaction):
    await i.response.defer(ephemeral=True)
    async with lock:
        for row in store.rows("SELECT * FROM entries WHERE guild=? AND author=?",(i.guild_id,i.user.id)):
            await purge(i.guild,row)
    await reply(i,"All your submissions have been withdrawn. New submissions require your approval.")

@entries.command(name="moderate",description="Lock, freeze, unfreeze, unlock, or dismiss a post")
@app_commands.checks.has_permissions(manage_messages=True)
async def moderate(i:discord.Interaction,message_link:str,action:str,board:str="main"):
    await i.response.defer(ephemeral=True)
    _,message_id=parse_message(message_link,i.guild_id)
    async with lock:
        rows=[r for r in store.entries(i.guild_id,message_id) if r["board"]==board]
        if not rows:
            raise ValueError("No matching entry.")
        for row in rows:
            if action=="dismiss":
                await purge(i.guild,row)
            elif action in ("lock","unlock","freeze","unfreeze"):
                field="locked" if action in ("lock","unlock") else "frozen"
                store.execute(f"UPDATE entries SET {field}=? WHERE guild=? AND board=? AND message=?",
                              (int(action in ("lock","freeze")),i.guild_id,board,row["message"]))
                await reconcile(i.guild,store.entry(i.guild_id,board,row["message"]))
            else:
                raise ValueError("Choose lock, unlock, freeze, unfreeze, or dismiss.")
    await reply(i,"Entry updated.")

@entries.command(name="random",description="Browse an approved posted take")
async def random_take(i:discord.Interaction,board:str="main"):
    rows=store.rows("SELECT * FROM entries WHERE guild=? AND board=? AND post IS NOT NULL",(i.guild_id,board))
    rows=[r for r in rows if public_channel(i.guild.get_channel(r["source"])) and public_channel(i.guild.get_channel(r["destination"]))]
    if not rows:
        await reply(i,"No posted entries.")
        return
    row=random.choice(rows)
    await reply(i,f"https://discord.com/channels/{i.guild_id}/{row['destination']}/{row['post']}")

@entries.command(name="stats",description="View aggregate board statistics")
async def stats(i:discord.Interaction,board:str="main"):
    row=store.rows("SELECT COUNT(*) n, COALESCE(SUM(score),0) total FROM entries WHERE guild=? AND board=? AND post IS NOT NULL",(i.guild_id,board))[0]
    await reply(i,f"🍅 {row['n']} posted takes • {row['total']} counted tomatoes")

@bot.tree.error
async def errors(i,error):
    original=getattr(error,"original",error)
    if isinstance(original,(ValueError,app_commands.MissingPermissions)):
        await reply(i,str(original)[:1500])
    else:
        log.error("Command failed",exc_info=(type(original),original,original.__traceback__))
        await reply(i,"Unable to finish. Check bot permissions and logs.")

if __name__=="__main__":
    bot.run(os.environ["DISCORD_TOKEN"])
