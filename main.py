import asyncio
import random
import sqlite3
from contextlib import closing
import discord
from discord.ext import commands
from discord import app_commands
import logging
from dotenv import load_dotenv
import os
from games.game2048 import game2048
from games.tictactoe import GameStartView, TicTacToeGame
from typing import Literal
import hashlib
from gif_search import setup_gif_command

# 1. Load configuration and token
load_dotenv()
token = os.getenv('DISCORD_TOKEN')

handler = logging.FileHandler(filename='discord.log', encoding='utf-8', mode='w')
intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix='.', intents=intents, help_command=None)
BIRBOPOLIS_GUILD_ID = discord.Object(id=1067041754169221150)
JOIN_ALERT_GUILD_ID = 1578444738846138400
JOIN_ALERT_USERNAME = "yukikotos"
JOIN_ALERT_CHANNEL_ID = 1578444739710034163
JOIN_ALERT_ROLE_ID = 1579084763979841636
JOIN_ALERT_MESSAGE = "@everyone\n{username} just joined the server! Wish him birthday!🎉🎂"
SHOWCASE_FORUM_CHANNEL_ID = 1580561643673223381
SHOWCASE_TEXT_CHANNEL_ID = 1583784199867859077
SHOWCASE_INCLUDE_TAGS = True
SHOWCASE_FORWARD_DB = os.path.join(os.path.dirname(__file__), "forum_forwards.sqlite3")
_forum_thread_locks: dict[int, asyncio.Lock] = {}
_forwarded_forum_thread_ids: set[int] = set()
_forum_media_forwarded_thread_ids: set[int] = set()
_forum_state_lock = asyncio.Lock()
_forum_state_loaded = False
_forum_backfill_complete = False
COLOR_ROLES: dict[str, str] = {
    "Silver":"#dce4ee",
    "Crimson": "#ad1442",
    "Hot pink":"#fa50a5",
    "Light pink":"#ec81b0",
    "Magenta":"#df50df",
    "Purple":"#bd65e0",
    "Violet":"#9175e6",
    "Indigo":"#496af0",
    "Blue":"#3498db",
    "Light Blue":"#84c4ee",
    "Aqua":"#2ef5f5",
    "Teal":"#1abc9c",
    "Light Green":"#96eea6",
    "Spring green":"#1ef68a",
    "Dark Green":"#1f8b4c",
    "Lime":"#93e274",
    "Yellow":"#eed14f",
    "Peach":"#e2ad90",
    "Orange":"#e67239",
    "Bright Orange":"#f1452a",
    "Light Brown":"#ca7f59",
    "Dark Brown":"#ac5a3f",
    "Red":"#eb3232"
}

# Setup gif command
setup_gif_command(bot)

# 2. Helper functions
def help_content(category):
    embed = discord.Embed(color=discord.Color.blue())
        
    if category == "general":
        embed.title = "Commands"
        embed.description = "`.` is the prefix and is currently unchangable"
        # embed.add_field(name="grape", value="Grape someone 🥀", inline=False)
        embed.add_field(name="howgay", value="Check how gay someone is 🏳️‍🌈", inline=False)
        embed.add_field(name="mimic", value="Copy what you say", inline=False)
        embed.add_field(name="gif", value="Search for a gif on Giphy and browse through results", inline=False)
        embed.add_field(name="game", value="Start playing a game\n `.help game` to see available games", inline=False)
        embed.add_field(name="colorroles", value="Create configured color roles that don't already exist (requires Manage Roles)", inline=False)
        embed.set_footer(text="More features on the way!")

    elif category == "game":
        embed.title = "Commands: Game"
        embed.description = "`.game {gamename}` to start a game"
        embed.add_field(name="2048", value="Play 2048!", inline=False)
        embed.add_field(name="tictactoe", value="Play Tic-Tac-Toe against the bot!", inline=False)

    return embed

def string_to_number(input_string: str) -> int:
    string_bytes = input_string.encode('utf-8')
    hash_object = hashlib.sha256(string_bytes)
    hash_string = hash_object.hexdigest()
    return int(hash_string, 16)

game_names = Literal["2048", "tictactoe"]
# 3. Bot Events
@bot.event
async def on_ready():
    global _forum_backfill_complete
    print(f"Logged in as {bot.user}")
    try:
        synced = await bot.tree.sync()
        print(f"Synced {len(synced)} commands")
    except Exception as e:
        print(f"Error syncing commands: {e}")

    if not _forum_backfill_complete:
        try:
            await forward_existing_forum_threads()
            _forum_backfill_complete = True
        except discord.HTTPException:
            logging.exception("Could not scan the showcase forum for unforwarded posts")

@bot.event
async def on_thread_create(thread: discord.Thread):
    if thread.parent_id == SHOWCASE_FORUM_CHANNEL_ID:
        await forward_showcase_thread(thread)

def create_showcase_embed(
    thread: discord.Thread, starter_message: discord.Message
) -> discord.Embed:
    uploader = starter_message.author
    embed = discord.Embed(
        title=thread.name,
        url=thread.jump_url,
        color=discord.Color.blurple(),
    )
    embed.set_author(
        name=uploader.display_name,
        url=f"https://discord.com/users/{uploader.id}",
        icon_url=uploader.display_avatar.url,
    )

    if SHOWCASE_INCLUDE_TAGS and thread.applied_tags:
        embed.description = f"Tags: {', '.join(tag.name for tag in thread.applied_tags)}"

    return embed


async def get_showcase_destination() -> discord.TextChannel:
    destination = bot.get_channel(SHOWCASE_TEXT_CHANNEL_ID)
    if destination is None:
        destination = await bot.fetch_channel(SHOWCASE_TEXT_CHANNEL_ID)
    if not isinstance(destination, discord.TextChannel):
        raise TypeError(
            f"Showcase destination {SHOWCASE_TEXT_CHANNEL_ID} is not a text channel"
        )
    return destination


async def forward_showcase_thread(thread: discord.Thread):
    global _forum_state_loaded
    lock = _forum_thread_locks.setdefault(thread.id, asyncio.Lock())
    async with lock:
        async with _forum_state_lock:
            if not _forum_state_loaded:
                with closing(sqlite3.connect(SHOWCASE_FORWARD_DB)) as database:
                    with database:
                        database.execute(
                            "CREATE TABLE IF NOT EXISTS forwarded_threads "
                            "(thread_id INTEGER PRIMARY KEY, "
                            "info_sent INTEGER NOT NULL DEFAULT 1)"
                        )
                        columns = {
                            row[1]
                            for row in database.execute(
                                "PRAGMA table_info(forwarded_threads)"
                            ).fetchall()
                        }
                        if "info_sent" not in columns:
                            database.execute(
                                "ALTER TABLE forwarded_threads "
                                "ADD COLUMN info_sent INTEGER NOT NULL DEFAULT 1"
                            )
                        rows = database.execute(
                            "SELECT thread_id, info_sent FROM forwarded_threads"
                        ).fetchall()
                _forum_media_forwarded_thread_ids.update(row[0] for row in rows)
                _forwarded_forum_thread_ids.update(
                    thread_id for thread_id, info_sent in rows if info_sent
                )
                _forum_state_loaded = True
        if thread.id in _forwarded_forum_thread_ids:
            return

        destination = await get_showcase_destination()

        try:
            starter_message = await thread.fetch_message(thread.id)
            if thread.id not in _forum_media_forwarded_thread_ids:
                await starter_message.forward(destination)
                with closing(sqlite3.connect(SHOWCASE_FORWARD_DB)) as database:
                    with database:
                        database.execute(
                            "INSERT OR IGNORE INTO forwarded_threads "
                            "(thread_id, info_sent) VALUES (?, 0)",
                            (thread.id,),
                        )
                _forum_media_forwarded_thread_ids.add(thread.id)

            embed = create_showcase_embed(thread, starter_message)
            await destination.send(embed=embed)
        except discord.HTTPException:
            logging.exception("Could not forward showcase thread %s", thread.id)
            return

        with closing(sqlite3.connect(SHOWCASE_FORWARD_DB)) as database:
            with database:
                database.execute(
                    "UPDATE forwarded_threads SET info_sent = 1 WHERE thread_id = ?",
                    (thread.id,),
                )
        _forwarded_forum_thread_ids.add(thread.id)

async def forward_existing_forum_threads():
    forum = bot.get_channel(SHOWCASE_FORUM_CHANNEL_ID)
    if forum is None:
        forum = await bot.fetch_channel(SHOWCASE_FORUM_CHANNEL_ID)
    if not isinstance(forum, discord.ForumChannel):
        raise TypeError(
            f"Showcase source {SHOWCASE_FORUM_CHANNEL_ID} is not a forum channel"
        )

    active_threads = [
        thread
        for thread in await forum.guild.active_threads()
        if thread.parent_id == SHOWCASE_FORUM_CHANNEL_ID
    ]
    for thread in active_threads:
        await forward_showcase_thread(thread)

    async for thread in forum.archived_threads(limit=None):
        await forward_showcase_thread(thread)

@bot.event
async def on_message(message):
    if message.author == bot.user: 
        return
    
    lmsg = message.content.casefold()

    if "birthday" in lmsg and "hitler" not in lmsg:
        await message.add_reaction("🎂")
    
    # if bot.user in message.mentions:
    #     await message.channel.send(embed=help_content("general"))

    await bot.process_commands(message)

@bot.event
async def on_member_join(member: discord.Member):
    if member.guild.id != JOIN_ALERT_GUILD_ID:
        return
    if member.name.casefold() != JOIN_ALERT_USERNAME.casefold():
        return

    role = member.guild.get_role(JOIN_ALERT_ROLE_ID)
    if role is None:
        logging.error(
            "Birthday role %s is unavailable in guild %s",
            JOIN_ALERT_ROLE_ID,
            member.guild.id,
        )
    else:
        try:
            await member.add_roles(role, reason="Birthday role assigned on join")
        except discord.HTTPException:
            logging.exception(
                "Could not assign birthday role %s to member %s",
                JOIN_ALERT_ROLE_ID,
                member.id,
            )

    channel = bot.get_channel(JOIN_ALERT_CHANNEL_ID)
    if channel is None:
        logging.error("Join alert channel %s is unavailable", JOIN_ALERT_CHANNEL_ID)
        return

    await channel.send(
        JOIN_ALERT_MESSAGE.format(username=member.mention),
        allowed_mentions=discord.AllowedMentions(everyone=True, users=True, roles=False),
    )

# 4. Slash Commands & Context Menus
@bot.tree.command(name="ping", description="Replies with pong", guild=BIRBOPOLIS_GUILD_ID)
async def ping(interaction: discord.Interaction):
    await interaction.response.send_message("pong")

@bot.tree.command(name="post", description="Migrate an old showcase post")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(
    message_ids="Message IDs separated by commas or spaces, from this channel",
    tags="Comma-separated tags, for example: Art, 2D",
)
async def post(interaction: discord.Interaction, message_ids: str, tags: str):
    channel = interaction.channel
    if not isinstance(channel, (discord.TextChannel, discord.Thread)):
        await interaction.response.send_message(
            "Run this command in the text channel containing the source message.",
            ephemeral=True,
        )
        return

    raw_message_ids = message_ids.replace(",", " ").split()
    if not raw_message_ids:
        await interaction.response.send_message(
            "Enter one or more message IDs, separated by commas or spaces.",
            ephemeral=True,
        )
        return
    if any(
        not message_id.isascii() or not message_id.isdigit() or len(message_id) > 20
        for message_id in raw_message_ids
    ):
        await interaction.response.send_message(
            "Every message ID must be a positive number containing no more than 20 digits.",
            ephemeral=True,
        )
        return
    source_message_ids = [int(message_id) for message_id in raw_message_ids]
    if any(message_id <= 0 for message_id in source_message_ids):
        await interaction.response.send_message(
            "Message IDs must be positive numbers.",
            ephemeral=True,
        )
        return

    tag_names = list(dict.fromkeys(tag.strip() for tag in tags.split(",") if tag.strip()))
    if not tag_names:
        await interaction.response.send_message(
            "Enter at least one tag, separated by commas.",
            ephemeral=True,
        )
        return
    tag_line = f"Tags: {', '.join(tag_names)}"
    if len(tag_line) > 4096:
        await interaction.response.send_message(
            "The tag list is too long for an embed.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        destination = await get_showcase_destination()
    except discord.NotFound:
        logging.exception("Showcase destination %s was not found", SHOWCASE_TEXT_CHANNEL_ID)
        await interaction.followup.send(
            "The configured showcase channel could not be found.",
            ephemeral=True,
        )
        return
    except discord.Forbidden:
        logging.exception("Permission denied accessing showcase channel %s", SHOWCASE_TEXT_CHANNEL_ID)
        await interaction.followup.send(
            "I don't have permission to post in the showcase channel.",
            ephemeral=True,
        )
        return
    except discord.HTTPException:
        logging.exception("Could not access showcase channel %s", SHOWCASE_TEXT_CHANNEL_ID)
        await interaction.followup.send(
            "Discord couldn't access the showcase channel.",
            ephemeral=True,
        )
        return
    except TypeError:
        logging.exception("Showcase destination is not a text channel")
        await interaction.followup.send(
            "The configured showcase destination is not a text channel.",
            ephemeral=True,
        )
        return

    migrated_count = 0
    not_found_ids: list[int] = []
    failed_message_id: int | None = None
    failure_detail: str | None = None
    partial_forward_sent = False

    for source_message_id in source_message_ids:
        try:
            source_message = await channel.fetch_message(source_message_id)
        except discord.NotFound:
            not_found_ids.append(source_message_id)
            continue
        except discord.Forbidden:
            logging.exception(
                "Permission denied reading message %s from channel %s",
                source_message_id,
                channel.id,
            )
            failed_message_id = source_message_id
            failure_detail = "I don't have permission to read the source message."
            break
        except discord.HTTPException:
            logging.exception(
                "Could not read message %s from channel %s",
                source_message_id,
                channel.id,
            )
            failed_message_id = source_message_id
            failure_detail = "Discord couldn't read the source message."
            break

        try:
            await source_message.forward(destination)
            partial_forward_sent = True
            embed = discord.Embed(
                description=tag_line,
                color=discord.Color.blurple(),
            )
            embed.set_author(
                name=source_message.author.display_name,
                url=f"https://discord.com/users/{source_message.author.id}",
                icon_url=source_message.author.display_avatar.url,
            )
            await destination.send(
                embed=embed,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.NotFound:
            logging.exception("Message or showcase destination not found during migration")
            failed_message_id = source_message_id
            failure_detail = "Discord could not find the message or showcase destination."
            break
        except discord.Forbidden:
            logging.exception("Permission denied while migrating message %s", source_message_id)
            failed_message_id = source_message_id
            failure_detail = "I don't have permission to forward or post the message."
            break
        except discord.HTTPException:
            logging.exception("Could not migrate message %s", source_message_id)
            failed_message_id = source_message_id
            failure_detail = "Discord couldn't complete the migration."
            break
        else:
            migrated_count += 1
            partial_forward_sent = False

    summary = f"Migrated {migrated_count} of {len(source_message_ids)} message(s)."
    if not_found_ids:
        missing_summary = ", ".join(f"`{message_id}`" for message_id in not_found_ids[:10])
        if len(not_found_ids) > 10:
            missing_summary += f" and {len(not_found_ids) - 10} more"
        summary += f" Could not find: {missing_summary}."
    if failed_message_id is not None and failure_detail is not None:
        summary += f" Stopped at `{failed_message_id}`: {failure_detail}"
        if partial_forward_sent:
            summary += " Its forward may already be posted; check the showcase channel before retrying."

    await interaction.followup.send(
        summary,
        ephemeral=True,
    )

@bot.hybrid_command(name="addcolorroles", description="Create configured color roles that don't already exist")
@commands.guild_only()
@commands.has_guild_permissions(manage_roles=True)
@app_commands.default_permissions(manage_roles=True)
async def colorroles(ctx: commands.Context):
    guild = ctx.guild
    if guild is None:
        await ctx.send("This command can only be used in a server.")
        return

    bot_member = guild.me
    if bot_member is None or not bot_member.guild_permissions.manage_roles:
        await ctx.send("I need the Manage Roles permission to create roles.")
        return

    if not COLOR_ROLES:
        await ctx.send("No color roles are configured. Add role names and #RRGGBB color codes to COLOR_ROLES in main.py.")
        return

    configured_roles: list[tuple[str, discord.Colour]] = []
    for role_name, color_code in COLOR_ROLES.items():
        if len(color_code) != 7 or not color_code.startswith("#"):
            await ctx.send(f"Invalid color code for {role_name!r}. Use the #RRGGBB format.")
            return
        try:
            color = discord.Colour(int(color_code[1:], 16))
        except ValueError:
            await ctx.send(f"Invalid color code for {role_name!r}. Use the #RRGGBB format.")
            return
        configured_roles.append((role_name, color))

    existing_names = {role.name.casefold() for role in guild.roles}
    created_count = 0
    skipped_count = 0
    for role_name, color in configured_roles:
        normalized_name = role_name.casefold()
        if normalized_name in existing_names:
            skipped_count += 1
            continue

        await guild.create_role(name=role_name, colour=color)
        existing_names.add(normalized_name)
        created_count += 1

    await ctx.send(
        f"Created {created_count} color role(s); "
        f"skipped {skipped_count} because the name was already in use."
    )

@bot.tree.context_menu(name="Capitalize")
async def capitalize_text(interaction: discord.Interaction, message: discord.Message):
    await interaction.response.send_message(f"{message.content.upper()}")

# 5. Prefix Commands
@bot.hybrid_command()
async def hello(ctx):
    await ctx.send(f"Throughout heaven and earth, I alone am the brainrotten one!")

@bot.hybrid_command()
async def howgay(ctx, arg: discord.Member):
    gayrate = string_to_number(arg.display_name) % 101
    await ctx.send(f"{arg.mention} is {gayrate}% gay " + "[`" + round(gayrate/10)*"🏳️‍🌈" + (10-round(gayrate/10))*"⬛" + "`]")

# @bot.hybrid_command()
# async def grape(ctx, arg: discord.Member):
#     rand = random.randint(1, 100)
#     if rand <= 20:
#         ext = "was brutally graped 😢🍇"
#     elif rand <= 60:
#         ext = "got graped 🍇"
#     elif rand <= 80:
#         ext = "barely escaped being graped 😅"
#     elif rand <= 95:
#         ext = "fled from the graper 🏃‍♂️💨"
#     else:
#         ext = "kicked the graper in the balls ⚽⚽"
#     await ctx.send(arg.mention + " " + ext)

@bot.hybrid_command()
async def mimic(ctx, *, arg):
    await ctx.send(arg)

@bot.tree.context_menu(name="Forward slash directory")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def directory(interaction: discord.Interaction, message: discord.Message):
    await interaction.response.send_message(message.content.replace("\\", "/"))

@bot.hybrid_command()
async def help(ctx, category: Literal["game"] | None = None):
    if not category:
        embcontent = help_content("general")
    else:
        embcontent = help_content(category.lower())
    await ctx.send(embed=embcontent)


@bot.hybrid_command()
@app_commands.choices(name=[
    app_commands.Choice(name=game, value=game) for game in game_names.__args__
])
async def game(ctx, name: str):
    if not name:
        await ctx.send(embed=help_content("game"))
        return

    gamename = name.lower()

    if gamename == "2048":
        gameview = game2048(player=ctx.author)

    elif gamename == "tictactoe":
        start_view = GameStartView(ctx.author.id)
        setup_msg = await ctx.send("Would you like to go first (X) or second (O)?\nYou can't win either way LOL", view=start_view)
        
        await start_view.wait()
        
        if start_view.choice is None:
            await setup_msg.edit(content="Game setup timed out.", view=None)
            return
            
        bot_goes_first = start_view.choice
        await setup_msg.delete()

        # Start the interactive Tic-Tac-Toe game loop
        game_instance = TicTacToeGame(ctx, bot_goes_first)
        await game_instance.start()
        return 

    else:
        await ctx.send(gamename + " is not an available game twin 🫩✌️\n\n`.help game` _for more info_")
        return
    
    await ctx.send(embed=gameview.get_game_display(), view=gameview)

# 6. Start the bot (This must be the very last line of the file)
bot.run(token, log_handler=handler, log_level=logging.DEBUG)