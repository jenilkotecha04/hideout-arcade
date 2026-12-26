import os
import time
import random
import asyncio
import discord
from discord import app_commands
from discord.ext import commands, tasks
from discord.ui import View, Button
from dotenv import load_dotenv
import database as db

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = int(os.getenv("GUILD_ID") or 0)
ARCADE_CHANNEL_ID = int(os.getenv("ARCADE_CHANNEL_ID") or 0)
LOG_CHANNEL_ID = int(os.getenv("LOG_CHANNEL_ID") or 0)

# SHOP CONFIG

PETS = {
    "clover": {"name": "🍀 Lucky Clover", "price": 1000, "bonus": 0.05, "flip_odds": 0.51, "desc": "+5% payout boost & 51% coinflip odds"},
    "cat":    {"name": "🐈‍⬛ Midnight Cat", "price": 3500, "bonus": 0.12, "flip_odds": 0.53, "desc": "+12% payout boost & 53% coinflip odds"},
    "fox":    {"name": "🦊 Golden Kitsune", "price": 10000, "bonus": 0.25, "flip_odds": 0.55, "desc": "+25% payout boost & 55% coinflip odds"},
    "dragon": {"name": "🐉 Neon Dragon", "price": 25000, "bonus": 0.40, "flip_odds": 0.58, "desc": "+40% payout boost & 58% coinflip odds"},
}

SHOP_ROLES = {
    "regular": {"name": "🎲 Arcade Regular", "price": 2500, "color": 0x3498DB, "desc": "Official member badge & blue nameplate"},
    "vip":     {"name": "💎 VIP High Roller", "price": 15000, "color": 0x9B59B6, "desc": "Prestigious purple VIP role in member list"},
    "whale":   {"name": "👑 Skyline Whale", "price": 50000, "color": 0xF1C40F, "desc": "Ultimate gold flex role for server elites"},
}

TICKET_PRICE = 100
MAX_BET = 50000
MAX_TICKETS_PER_USER = 10
LOTTERY_INTERVAL_HOURS = 12

def apply_pet_bonus(base_profit: int, pet_id: str) -> tuple[int, int]:
    if pet_id in PETS:
        bonus = int(base_profit * PETS[pet_id]["bonus"])
        return base_profit + bonus, bonus
    return base_profit, 0

DEFAULT_PREFIX = "."

async def get_prefix(bot, message):
    if not message.guild:
        return DEFAULT_PREFIX
    prefix = await db.get_meta(f"prefix_{message.guild.id}")
    return prefix or DEFAULT_PREFIX

class CasinoBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix=get_prefix, intents=intents, help_command=None)
        self.next_lottery_draw = int(time.time()) + (LOTTERY_INTERVAL_HOURS * 3600)

    async def setup_hook(self):
        await db.init_db()
        await db.init_meta_table()
        saved_draw = await db.get_meta("next_lottery_draw")
        if saved_draw is not None:
            self.next_lottery_draw = int(saved_draw)
        else:
            self.next_lottery_draw = int(time.time()) + (LOTTERY_INTERVAL_HOURS * 3600)
            await db.set_meta("next_lottery_draw", self.next_lottery_draw)

        synced = await self.tree.sync()
        self.lottery_loop.start()
        self.chat_drop_loop.start()
        print(f"Synced {len(synced)} global slash command(s)!")

    def get_arcade_channel(self):
        guild = self.get_guild(GUILD_ID)
        if not guild:
            return None
        if ARCADE_CHANNEL_ID:
            ch = guild.get_channel(ARCADE_CHANNEL_ID)
            if ch:
                return ch
        for ch in guild.text_channels:
            if ch.permissions_for(guild.me).send_messages:
                return ch
        return None

    # WEIGHTED 3-PLAYER LOTTERY DRAW (MIN 3 TICKETS FROM DIFFRENT USERS NEEDED FOR LOTTERY)

    @tasks.loop(minutes=1)
    async def lottery_loop(self):
        now = int(time.time())
        if now < self.next_lottery_draw:
            return

        tickets = await db.get_lottery_tickets()
        unique_players = set(tickets)

        if len(tickets) < 3 or len(unique_players) < 3:
            self.next_lottery_draw = now + 3600  # Retry in 1 hour while testing
            await db.set_meta("next_lottery_draw", self.next_lottery_draw)
            return

        self.next_lottery_draw = now + (LOTTERY_INTERVAL_HOURS * 3600)
        await db.set_meta("next_lottery_draw", self.next_lottery_draw)

        pot = len(tickets) * TICKET_PRICE
        winner_id = random.choice(tickets)
        winner_tickets = tickets.count(winner_id)
        win_chance = (winner_tickets / len(tickets)) * 100

        await db.update_balance(winner_id, pot)
        await db.clear_lottery()

        channel = self.get_arcade_channel()
        if channel:
            embed = discord.Embed(
                title="🎟️ LOTTERY WINNER DRAWN!",
                description=(
                    f"🎉 Congratulations <@{winner_id}>!\n\n"
                    f"💰 **Jackpot Won:** `{pot:,}` chips\n"
                    f"🎫 **Winning Odds:** `{win_chance:.1f}%` (`{winner_tickets}/{len(tickets)}` tickets across `{len(unique_players)}` players)\n"
                    f"⏳ Next draw in **{LOTTERY_INTERVAL_HOURS} hours**. Use `/buyticket` to enter!"
                ),
                color=0xF1C40F
            )
            await channel.send(content=f"<@{winner_id}>", embed=embed)

    @lottery_loop.before_loop
    async def before_lottery(self):
        await self.wait_until_ready()

    # CHIP DROPS
    
    @tasks.loop(minutes=45)
    async def chat_drop_loop(self):
        channel = self.get_arcade_channel()
        if not channel:
            return

        reward = random.randint(150, 400)
        view = ChipDropView(reward=reward)
        embed = discord.Embed(
            title="💰 CHIP HEIST DROP!",
            description=f"An armored chip crate just dropped in chat containing **{reward:,}** chips!\nFirst person to click **Claim Stash** takes it all!",
            color=0xE67E22
        )
        msg = await channel.send(embed=embed, view=view)
        view.message = msg

    @chat_drop_loop.before_loop
    async def before_chat_drop(self):
        await self.wait_until_ready()


class ChipDropView(View):
    def __init__(self, reward: int):
        super().__init__(timeout=300)
        self.reward = reward
        self.claimed = False
        self.message = None

    @discord.ui.button(label="Claim Stash", style=discord.ButtonStyle.green, emoji="💸")
    async def claim(self, interaction: discord.Interaction, button: Button):
        if self.claimed:
            return await interaction.response.send_message("Too slow! Someone already grabbed this drop.", ephemeral=True)

        self.claimed = True
        for child in self.children:
            child.disabled = True

        await db.update_balance(interaction.user.id, self.reward)
        embed = discord.Embed(
            title="💸 Chip Stash Claimed!",
            description=f"⚡ **{interaction.user.mention}** grabbed the crate and pocketed **+{self.reward:,}** chips!",
            color=0x2ECC71
        )
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()

    async def on_timeout(self):
        if not self.claimed and self.message:
            for child in self.children:
                child.disabled = True
            embed = discord.Embed(
                title="💨 Chip Drop Vanished",
                description="Nobody claimed the chip crate in time!",
                color=0x95A5A6
            )
            try:
                await self.message.edit(embed=embed, view=self)
            except Exception:
                pass


bot = CasinoBot()

async def log_admin_action(title: str, description: str, color: int = 0x3498DB):
    if not LOG_CHANNEL_ID:
        return
    channel = bot.get_channel(LOG_CHANNEL_ID)
    if channel is None:
        try:
            channel = await bot.fetch_channel(LOG_CHANNEL_ID)
        except Exception:
            return
    embed = discord.Embed(title=title, description=description, color=color)
    await channel.send(embed=embed)

@bot.event
async def on_ready():
    await bot.change_presence(
        activity=discord.Game(name="/help | Hideout Arcade")
    )
    print(f"Logged in as {bot.user.name} ({bot.user.id})")
    print("Bot is ready to roll!")

USAGE_HINTS = {
    "coinflip": "`{p}coinflip <bet> <heads|tails>` (aliases: `cf`)",
    "slots": "`{p}slots <bet>` (aliases: `slt`, `s`)",
    "dice": "`{p}dice <bet>` (aliases: `d`)",
    "blackjack": "`{p}blackjack <bet>` (aliases: `bj`)",
    "duel": "`{p}duel <@member> <bet>`",
    "give": "`{p}give <@member> <amount>` (aliases: `pay`, `send`)",
    "balance": "`{p}balance [@member]` (aliases: `bal`, `wallet`)",
    "buy": "`{p}buy <clover|cat|fox|dragon>`",
    "buyrole": "`{p}buyrole <regular|vip|whale>`",
    "buyticket": "`{p}buyticket [count]` (aliases: `ticket`, `tickets`)",
    "setprefix": "`{p}setprefix <prefix>`",
}

@bot.event
async def on_command_error(ctx: commands.Context, error: commands.CommandError):
    prefix = ctx.clean_prefix or "."
    cmd_name = ctx.command.qualified_name if ctx.command else ""
    hint = USAGE_HINTS.get(cmd_name, f"`{prefix}{cmd_name}`").format(p=prefix)

    if isinstance(error, commands.CommandOnCooldown):
        await ctx.send(f"⏳ Slow down! Try again in **{error.retry_after:.1f}s**.")
    elif isinstance(error, commands.MissingPermissions):
        await ctx.send("❌ You don't have permission to use this command.")
    elif isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(f"❌ Missing `{error.param.name}`. Usage: {hint}")
    elif isinstance(error, commands.BadArgument):
        await ctx.send(f"❌ Invalid input for `{cmd_name}`. Usage: {hint}")
    elif isinstance(error, commands.CommandNotFound):
        return
    else:
        print(f"Unhandled prefix error in {cmd_name}: {error}")
        await ctx.send(f"❌ Couldn't run that. Usage: {hint}")

# BASIC ECONOMY AND UTILITY COMMANDS 

@bot.hybrid_command(name="ping", description="Check bot response latency")
async def ping(ctx: commands.Context):
    latency = round(bot.latency * 1000)
    await ctx.send(f"🏓 Pong! Latency: `{latency}ms`")

@bot.hybrid_command(name="help", aliases=["h"], description="View all Hideout Arcade commands and how to play")
async def help_command(ctx: commands.Context):
    prefix = ctx.clean_prefix or "."
    embed = discord.Embed(
        title="🎮 Hideout Arcade — Player Guide",
        description=(
            f"Welcome to the arcade! Use `/` or `{prefix}` to play.\n"
            f"Shortforms work with `{prefix}` (shown in parentheses)."
        ),
        color=0x3498DB
    )
    embed.add_field(
        name="🪙 Economy & Social",
        value=(
            "`/balance [member]` (`bal`, `wallet`) — Check chips & active pet\n"
            "`/daily` (`dly`) — Claim 250 chips (24h cooldown)\n"
            "`/work` (`w`) — Work a shift for 100–280 chips (1h cooldown)\n"
            "`/give <member> <amount>` (`pay`, `send`) — Gift chips\n"
            "`/leaderboard` (`lbs`) — Top 10 richest players\n"
            "`/ping` — Check bot latency"
        ),
        inline=False
    )
    embed.add_field(
        name="🎰 Casino & PvP",
        value=(
            "`/coinflip <bet> <heads|tails>` (`cf`, use `h`/`t`) — Double your bet\n"
            "`/slots <bet>` (`slt`, `s`) — Spin the animated slot machine\n"
            "`/dice <bet>` (`d`) — Roll two dice against the dealer\n"
            "`/blackjack <bet>` (`bj`) — Play interactive 21 (Hit / Stand)\n"
            "`/duel <opponent> <bet>` — Challenge a member to a roll duel"
        ),
        inline=False
    )
    embed.add_field(
        name="🛍️ Shops & Community Events",
        value=(
            "`/shop` (`sh`) & `/buy <pet>` — Adopt lucky pets for boosts\n"
            "`/roleshop` & `/buyrole <role>` — Unlock colored flex roles\n"
            "`/lottery` (`lot`) & `/buyticket [count]` (`ticket`) — Jackpot draw\n"
            "`/sponsorheist` — Pay 1,000 chips to trigger a server-wide drop!\n"
            "💰 **Chat Heist Drops** — Random chip crates drop every 45 minutes!"
        ),
        inline=False
    )
    embed.add_field(
        name="🛠️ Admin (Staff Only)",
        value=(
            "`/setprefix <prefix>` — Change the server's text prefix\n"
            "`/addchips <member> <amount>` — Grant chips to a member\n"
            "`/removechips <member> <amount>` — Deduct chips from a member\n"
            "`/forcedraw` — Trigger the next lottery draw immediately"
        ),
        inline=False
    )
    embed.set_footer(text="Hideout Arcade • Good luck at the tables!")
    await ctx.send(embed=embed)

@bot.hybrid_command(name="setprefix", aliases=["sp"], description="[Admin] Change the bot's text command prefix for this server")
@app_commands.describe(prefix="New prefix (1-5 characters, no spaces)")
@commands.has_permissions(administrator=True)
async def setprefix(ctx: commands.Context, prefix: str):
    prefix = prefix.strip()
    if not prefix or len(prefix) > 5 or " " in prefix:
        return await ctx.send("❌ Prefix must be 1–5 characters with no spaces.", ephemeral=True)
    if not ctx.guild:
        return await ctx.send("❌ This command can only be used in a server.", ephemeral=True)

    await db.set_meta(f"prefix_{ctx.guild.id}", prefix)
    await log_admin_action(
        "🛠️ Admin Log — Prefix Changed",
        f"**Admin:** {ctx.author.mention}\n**New Prefix:** `{prefix}`",
        0x3498DB,
    )
    await ctx.send(f"✅ Server prefix updated to `{prefix}` (Example: `{prefix}balance`, `{prefix}daily`).")

@bot.hybrid_command(name="balance", aliases=["bal", "wallet"], description="Check your chip count and active pet")
async def balance(ctx: commands.Context, member: discord.Member = None):
    target = member or ctx.author
    user_data = await db.get_user(target.id)
    pet_id = user_data["pet"]
    pet_display = PETS[pet_id]["name"] if pet_id in PETS else "None"

    embed = discord.Embed(
        title="🪙 Vault Balance",
        description=(
            f"**{target.display_name}** holds **{user_data['balance']:,}** chips\n"
            f"🐾 **Companion:** {pet_display}"
        ),
        color=0xF1C40F
    )
    await ctx.send(embed=embed)

@bot.hybrid_command(name="daily", aliases=["dly"] , description="Claim daily allowance of 250 chips")
async def daily(ctx: commands.Context):
    success, result = await db.claim_daily(ctx.author.id)
    if success:
        embed = discord.Embed(
            title="☕ Daily Bonus Claimed",
            description=f"You received **+{result:,}** chips! Return in 24 hours.",
            color=0x2ECC71
        )
        await ctx.send(embed=embed)
    else:
        hours = result // 3600
        minutes = (result % 3600) // 60
        embed = discord.Embed(
            title="⏳ Cooldown Active",
            description=f"Already claimed today. Come back in **{hours}h {minutes}m**.",
            color=0xE74C3C
        )
        await ctx.send(embed=embed)

@bot.hybrid_command(name="give", aliases=["pay", "send"], description="Transfer or gift some of your chips to another member")
@app_commands.describe(recipient="The member you want to send chips to", amount="Number of chips to gift")
async def give(ctx: commands.Context, recipient: discord.Member, amount: int):
    if recipient.id == ctx.author.id:
        return await ctx.send("❌ You cannot send chips to yourself!", ephemeral=True)
    if recipient.bot:
        return await ctx.send("❌ Bots cannot hold chips!", ephemeral=True)
    if amount <= 0:
        return await ctx.send("❌ You must send at least 1 chip!", ephemeral=True)

    sender_data = await db.get_user(ctx.author.id)
    if not await db.take_chips(ctx.author.id, amount):
        return await ctx.send(
            f"❌ You do not have enough chips! Current balance: **{sender_data['balance']:,}**",
            ephemeral=True
        )

    await db.get_user(recipient.id)
    await db.update_balance(recipient.id, amount)

    embed = discord.Embed(
        title="🎁 Chip Gift Delivered",
        description=(
            f"**{ctx.author.mention}** transferred **{amount:,}** chips to **{recipient.mention}**!\n\n"
            f"💳 **{ctx.author.display_name}'s New Balance:** `{sender_data['balance'] - amount:,}` chips"
        ),
        color=0x2ECC71
    )
    await ctx.send(embed=embed)

@bot.hybrid_command(name="leaderboard", aliases=["lbs"], description="View the top richest players in Skyline Hideout")
async def leaderboard(ctx: commands.Context):
    top_list = await db.get_top_users(10)
    if not top_list:
        return await ctx.send("No high rollers in the vault yet!", ephemeral=True)

    desc = ""
    medals = ["🥇", "🥈", "🥉"]
    for idx, row in enumerate(top_list, start=1):
        uid, bal = row[0], row[1]
        pet_id = row[2] if len(row) > 2 else "none"
        pet_badge = f" ({PETS[pet_id]['name'].split()[0]})" if pet_id in PETS else ""
        medal = medals[idx - 1] if idx <= 3 else f"`#{idx}`"
        desc += f"{medal} <@{uid}>{pet_badge} — **{bal:,}** chips\n"

    embed = discord.Embed(
        title="🏆 HIDEOUT ARCADE High Rollers",
        description=desc,
        color=0xF1C40F
    )
    await ctx.send(embed=embed)

# PET SHOP 

PET_CHOICES = {
    "clover": "clover",
    "cat": "cat",
    "fox": "fox",
    "dragon": "dragon",
}

ROLE_CHOICES = {
    "regular": "regular",
    "vip": "vip",
    "whale": "whale",
}

@bot.hybrid_command(name="shop", aliases=["sh"], description="Browse lucky pets that boost your gambling payouts")
async def shop(ctx: commands.Context):
    embed = discord.Embed(
        title="🐾 HIDEOUT ARCADE Lucky Pet & Luck Shop",
        description="Adopt a companion to passively boost your gambling payouts and luck!\nUse `/buy` to adopt one.",
        color=0x9B59B6
    )
    for key, info in PETS.items():
        embed.add_field(
            name=f"{info['name']} — `{info['price']:,}` chips",
            value=f"✨ {info['desc']}",
            inline=False
        )
    await ctx.send(embed=embed)

@bot.hybrid_command(name="buy", description="Adopt a lucky pet from the shop")
@app_commands.describe(pet="Choose which pet to adopt")
@app_commands.choices(pet=[
    app_commands.Choice(name="🍀 Lucky Clover (1,000 chips)", value="clover"),
    app_commands.Choice(name="🐈‍⬛ Midnight Cat (3,500 chips)", value="cat"),
    app_commands.Choice(name="🦊 Golden Kitsune (10,000 chips)", value="fox"),
    app_commands.Choice(name="🐉 Neon Dragon (25,000 chips)", value="dragon"),
])
async def buy(ctx: commands.Context, pet: str):
    pet_key = PET_CHOICES.get(pet.lower().strip())
    if not pet_key:
        p = ctx.clean_prefix or "."
        return await ctx.send(
            f"❌ Invalid pet. Choose `clover`, `cat`, `fox`, or `dragon`. Example: `{p}buy clover`",
            ephemeral=True,
        )

    pet_info = PETS[pet_key]
    user_data = await db.get_user(ctx.author.id)

    if user_data["pet"] == pet_key:
        return await ctx.send(f"You already have **{pet_info['name']}** equipped!", ephemeral=True)

    if not await db.take_chips(ctx.author.id, pet_info["price"]):
        return await ctx.send(
            f"❌ You need **{pet_info['price']:,}** chips for {pet_info['name']} (you have **{user_data['balance']:,}**).",
            ephemeral=True
        )

    await db.set_pet(ctx.author.id, pet_key)

    embed = discord.Embed(
        title="🎉 Companion Adopted!",
        description=(
            f"You adopted **{pet_info['name']}** for `{pet_info['price']:,}` chips!\n"
            f"✨ **Active Buff:** {pet_info['desc']}"
        ),
        color=0x2ECC71
    )
    await ctx.send(embed=embed)

# ROLE SHOP

@bot.hybrid_command(name="roleshop", aliases=["rs"], description="Browse exclusive server flex roles you can unlock with chips")
async def roleshop(ctx: commands.Context):
    embed = discord.Embed(
        title="🎭 HIDEOUT ARCADE Prestige Role Shop",
        description="Stand out in the member list with custom colored roles!\nUse `/buyrole` to unlock one.",
        color=0xE91E63
    )
    for key, info in SHOP_ROLES.items():
        embed.add_field(
            name=f"{info['name']} — `{info['price']:,}` chips",
            value=f"🎖️ {info['desc']}",
            inline=False
        )
    await ctx.send(embed=embed)

@bot.hybrid_command(name="buyrole", aliases=["br"], description="Purchase an exclusive colored server role")
@app_commands.describe(role="Choose which server role to unlock")
@app_commands.choices(role=[
    app_commands.Choice(name="🎲 Arcade Regular (2,500 chips)", value="regular"),
    app_commands.Choice(name="💎 VIP High Roller (15,000 chips)", value="vip"),
    app_commands.Choice(name="👑 Skyline Whale (50,000 chips)", value="whale"),
])
async def buyrole(ctx: commands.Context, role: str):
    role_key = ROLE_CHOICES.get(role.lower().strip())
    if not role_key:
        p = ctx.clean_prefix or "."
        return await ctx.send(
            f"❌ Invalid role. Choose `regular`, `vip`, or `whale`. Example: `{p}br vip`",
            ephemeral=True,
        )

    role_info = SHOP_ROLES[role_key]
    user_data = await db.get_user(ctx.author.id)

    if user_data["balance"] < role_info["price"]:
        return await ctx.send(
            f"❌ You need **{role_info['price']:,}** chips for **{role_info['name']}** (you have **{user_data['balance']:,}**).",
            ephemeral=True
        )

    guild = ctx.guild
    if not guild:
        return await ctx.send("❌ This command can only be used in a server.", ephemeral=True)

    discord_role = discord.utils.get(guild.roles, name=role_info["name"])

    try:
        if discord_role is None:
            discord_role = await guild.create_role(
                name=role_info["name"],
                color=discord.Color(role_info["color"]),
                hoist=True,
                reason="Hideout Arcade Role Shop"
            )
        if discord_role in ctx.author.roles:
            return await ctx.send(f"You already own the **{role_info['name']}** role!", ephemeral=True)

        if not await db.take_chips(ctx.author.id, role_info["price"]):
            return await ctx.send("❌ You don't have enough chips!", ephemeral=True)
        try:
            await ctx.author.add_roles(discord_role)
        except discord.HTTPException:
            await db.update_balance(ctx.author.id, role_info["price"])
            raise
    except discord.Forbidden:
        return await ctx.send(
            "❌ I don't have permission to assign roles! Ask an admin to drag my bot role above the shop roles in Server Settings.",
            ephemeral=True
        )

    embed = discord.Embed(
        title="🎖️ Prestige Role Unlocked!",
        description=f"You unlocked {discord_role.mention} for `{role_info['price']:,}` chips!",
        color=role_info["color"]
    )
    await ctx.send(embed=embed)

# COMMUNITY LOTTERY

@bot.hybrid_command(name="lottery", aliases=["lot"], description="Check the current community lottery jackpot, your odds, and time left")
async def lottery(ctx: commands.Context):
    tickets = await db.get_lottery_tickets()
    total_tickets = len(tickets)
    unique_players = len(set(tickets))
    pot = total_tickets * TICKET_PRICE
    user_tickets = tickets.count(ctx.author.id)

    effective_pool = max(3, total_tickets)
    win_chance = (user_tickets / effective_pool * 100) if user_tickets > 0 else 0.0
    odds_note = " (pending 3 players)" if (total_tickets < 3 or unique_players < 3) else ""

    remaining = max(0, bot.next_lottery_draw - int(time.time()))
    hours = remaining // 3600
    minutes = (remaining % 3600) // 60

    status_text = (
        "✅ **Draw Ready!** Minimum requirements met."
        if (total_tickets >= 3 and unique_players >= 3)
        else f"⚠️ **Waiting for Players:** Needs at least `3` tickets from `3` different players (`{unique_players}/3` joined)."
    )

    embed = discord.Embed(
        title="🎟️ HIDEOUT ARCADE Community Jackpot",
        description=(
            f"💰 **Current Prize Pool:** `{pot:,}` chips\n"
            f"🎫 **Total Tickets Sold:** `{total_tickets}` (from `{unique_players}` players)\n"
            f"👤 **Your Tickets:** `{user_tickets}/{MAX_TICKETS_PER_USER}` (**{win_chance:.1f}%** win chance{odds_note})\n"
            f"⏳ **Next Draw Check In:** `{hours}h {minutes}m`\n\n"
            f"{status_text}\n"
            f"Use `/buyticket` (`{TICKET_PRICE}` chips each) to boost your odds!"
        ),
        color=0xF1C40F
    )
    await ctx.send(embed=embed)

@bot.hybrid_command(name="buyticket", aliases=["ticket","tickets"], description="Buy tickets for the community lottery jackpot")
@app_commands.describe(count="Number of tickets to buy (100 chips each, max 10)")
async def buyticket(ctx: commands.Context, count: int = 1):
    if count <= 0:
        return await ctx.send("❌ You must buy at least 1 ticket!", ephemeral=True)

    tickets = await db.get_lottery_tickets()
    current_user_tickets = tickets.count(ctx.author.id)

    if current_user_tickets + count > MAX_TICKETS_PER_USER:
        return await ctx.send(
            f"❌ Max `{MAX_TICKETS_PER_USER}` tickets per draw! You already hold `{current_user_tickets}`.",
            ephemeral=True
        )

    total_cost = count * TICKET_PRICE
    user_data = await db.get_user(ctx.author.id)
    if not await db.take_chips(ctx.author.id, total_cost):
        return await ctx.send(
            f"❌ You need **{total_cost:,}** chips for `{count}` ticket(s) (you have **{user_data['balance']:,}**).",
            ephemeral=True
        )

    await db.add_lottery_tickets(ctx.author.id, count)

    new_total_tickets = len(tickets) + count
    new_unique_players = len(set(tickets + [ctx.author.id]))
    new_user_tickets = current_user_tickets + count
    new_pot = new_total_tickets * TICKET_PRICE

    effective_pool = max(3, new_total_tickets)
    new_odds = (new_user_tickets / effective_pool) * 100
    odds_note = " *(pending 3 players)*" if (new_total_tickets < 3 or new_unique_players < 3) else ""

    embed = discord.Embed(
        title="🎟️ Lottery Tickets Purchased!",
        description=(
            f"**{ctx.author.mention}** bought `{count}` ticket(s) for `{total_cost:,}` chips!\n"
            f"📊 **Your Current Win Chance:** `{new_odds:.1f}%`{odds_note}\n"
            f"💰 **New Jackpot Pool:** `{new_pot:,}` chips"
        ),
        color=0x2ECC71
    )
    await ctx.send(embed=embed)

# GAMBLING COMMANDS

# COINFLIP 

COIN_CHOICES = {
    "h": "heads",
    "heads": "heads",
    "t": "tails",
    "tails": "tails",
}

@bot.hybrid_command(name="coinflip", aliases=["cf"], description="Flip a coin to double your bet")
@commands.cooldown(1, 3.0, commands.BucketType.user)
@app_commands.describe(bet="Amount of chips to wager", choice="Heads or Tails (h/t)")
@app_commands.choices(choice=[
    app_commands.Choice(name="Heads 🪙", value="heads"),
    app_commands.Choice(name="Tails 🦅", value="tails"),
])
async def coinflip(ctx: commands.Context, bet: int, choice: str):
    normalized = COIN_CHOICES.get(choice.lower().strip())
    if not normalized:
        prefix = ctx.clean_prefix or "."
        return await ctx.send(
            f"❌ Choose `heads` (`h`) or `tails` (`t`). Example: `{prefix}cf 100 h`",
            ephemeral=True,
        )

    if bet <= 0 or bet > MAX_BET:
        return await ctx.send(f"❌ Your bet must be between 1 and {MAX_BET:,} chips!", ephemeral=True)

    user_data = await db.get_user(ctx.author.id)
    if not await db.take_chips(ctx.author.id, bet):
        return await ctx.send(
            f"❌ You don't have enough chips! Current balance: **{user_data['balance']:,}**",
            ephemeral=True,
        )

    pet_id = user_data["pet"]
    win_chance = PETS[pet_id]["flip_odds"] if pet_id in PETS else 0.50
    win = random.random() < win_chance
    outcome = normalized if win else ("tails" if normalized == "heads" else "heads")

    if win:
        total_win, bonus = apply_pet_bonus(bet, pet_id)
        await db.update_balance(ctx.author.id, bet + total_win)
        bonus_text = f"\n🐾 *{PETS[pet_id]['name']} Luck Bonus:* **+{bonus:,}** chips!" if bonus > 0 else ""
        embed = discord.Embed(
            title="🪙 Coin Flip — You Won!",
            description=f"The coin landed on **{outcome.capitalize()}**!\nYou earned **+{total_win:,}** chips 🎉{bonus_text}",
            color=0x2ECC71,
        )
    else:
        embed = discord.Embed(
            title="🪙 Coin Flip — You Lost!",
            description=f"The coin landed on **{outcome.capitalize()}**.\nYou lost **{bet:,}** chips 💸",
            color=0xE74C3C,
        )

    await ctx.send(embed=embed)

 # SLOTS

@bot.hybrid_command(name="slots", aliases=["slt", "s"], description="Spin the neon slot machine")
@commands.cooldown(1, 5.0, commands.BucketType.user)
@app_commands.describe(bet="Amount of chips to wager")
async def slots(ctx: commands.Context, bet: int):
    if bet <= 0 or bet > MAX_BET:
        return await ctx.send(f"❌ Your bet must be between 1 and {MAX_BET:,} chips!", ephemeral=True)

    user_data = await db.get_user(ctx.author.id)
    if not await db.take_chips(ctx.author.id, bet):
        return await ctx.send(
            f"❌ You don't have enough chips! Current balance: **{user_data['balance']:,}**",
            ephemeral=True
        )

    pet_id = user_data["pet"]
    symbols = ["🍒", "🍋", "🔔", "⭐", "💎"]
    s1, s2, s3 = random.choice(symbols), random.choice(symbols), random.choice(symbols)

    def r():
        return random.choice(symbols)

    embed = discord.Embed(
        title="🎰 hideout arcade Slots — Spinning...",
        description=f"**[ {r()} | {r()} | {r()} ]**\n\n🎲 Wager: `{bet:,}` chips...",
        color=0x9B59B6
    )
    msg = await ctx.send(embed=embed)

    frames = [
        f"**[ {r()} | {r()} | {r()} ]**\n\n🎲 Wager: `{bet:,}` chips...",
        f"**[ {s1} | {r()} | {r()} ]**\n\n🎲 Wager: `{bet:,}` chips...",
        f"**[ {s1} | {r()} | {r()} ]**\n\n🎲 Wager: `{bet:,}` chips...",
        f"**[ {s1} | {s2} | {r()} ]**\n\n🎲 Wager: `{bet:,}` chips...",
        f"**[ {s1} | {s2} | {r()} ]**\n\n🎲 Wager: `{bet:,}` chips...",
    ]
    for frame in frames:
        await asyncio.sleep(0.85)
        embed.description = frame
        await msg.edit(embed=embed)

    await asyncio.sleep(0.85)

    if s1 == s2 == s3:
        multiplier = 5 if s1 == "💎" else 3
        net_profit, bonus = apply_pet_bonus(bet * multiplier, pet_id)
        await db.update_balance(ctx.author.id, bet + net_profit)
        bonus_text = f"\n🐾 *{PETS[pet_id]['name']} Luck Bonus:* **+{bonus:,}** chips!" if bonus > 0 else ""
        final_embed = discord.Embed(
            title="🎰 hideout arcade Slots — JACKPOT!",
            description=f"**[ {s1} | {s2} | {s3} ]**\n\n🎉 Triple match! You won **+{net_profit:,}** chips!{bonus_text}",
            color=0xF1C40F
        )
    elif s1 == s2 or s2 == s3 or s1 == s3:
        net_profit, bonus = apply_pet_bonus(int(bet * 0.5), pet_id)
        await db.update_balance(ctx.author.id, bet + net_profit)
        bonus_text = f"\n🐾 *{PETS[pet_id]['name']} Luck Bonus:* **+{bonus:,}** chips!" if bonus > 0 else ""
        final_embed = discord.Embed(
            title="🎰 hideout arcade Slots — Nice Spin!",
            description=f"**[ {s1} | {s2} | {s3} ]**\n\n✨ Pair match! You won **+{net_profit:,}** chips!{bonus_text}",
            color=0x3498DB
        )
    else:
        final_embed = discord.Embed(
            title="🎰 hideout arcade Slots — You Lost!",
            description=f"**[ {s1} | {s2} | {s3} ]**\n\n💸 No matches. You lost **{bet:,}** chips.",
            color=0xE74C3C
        )

    await msg.edit(embed=final_embed)

# DICE 

@bot.hybrid_command(name="dice", aliases=["d"], description="Roll two dice against the dealer")
@app_commands.describe(bet="Amount of chips to wager")
@commands.cooldown(1, 3.0, commands.BucketType.user)
async def dice(ctx: commands.Context, bet: int):
    if bet <= 0 or bet > MAX_BET:
        return await ctx.send(f"❌ Your bet must be between 1 and {MAX_BET:,} chips!", ephemeral=True)

    user_data = await db.get_user(ctx.author.id)
    if not await db.take_chips(ctx.author.id, bet):
        return await ctx.send(
            f"❌ You don't have enough chips! Current balance: **{user_data['balance']:,}**",
            ephemeral=True
        )

    pet_id = user_data["pet"]
    p1, p2 = random.randint(1, 6), random.randint(1, 6)
    d1, d2 = random.randint(1, 6), random.randint(1, 6)
    p_total = p1 + p2
    d_total = d1 + d2

    rolling_embed = discord.Embed(
        title="🎲 hideout arcade Dice — Rolling...",
        description=(
            f"👤 **You:** `[{random.randint(1, 6)}]` `[{random.randint(1, 6)}]`\n"
            f"🏠 **Dealer:** `[ ? ]` `[ ? ]`"
        ),
        color=0x3498DB
    )
    msg = await ctx.send(embed=rolling_embed)

    for _ in range(2):
        await asyncio.sleep(0.6)
        rolling_embed.description = (
            f"👤 **You:** `[{random.randint(1, 6)}]` `[{random.randint(1, 6)}]`\n"
            f"🏠 **Dealer:** `[ ? ]` `[ ? ]`"
        )
        await msg.edit(embed=rolling_embed)

    await asyncio.sleep(0.6)
    rolling_embed.description = (
        f"👤 **You rolled:** `{p1}` + `{p2}` = **{p_total}**\n"
        f"🏠 **Dealer:** `[{random.randint(1, 6)}]` `[{random.randint(1, 6)}]`"
    )
    await msg.edit(embed=rolling_embed)

    await asyncio.sleep(0.7)
    if p_total > d_total:
        net_profit, bonus = apply_pet_bonus(bet, pet_id)
        await db.update_balance(ctx.author.id, bet + net_profit)
        bonus_text = f"\n🐾 *{PETS[pet_id]['name']} Luck Bonus:* **+{bonus:,}** chips!" if bonus > 0 else ""
        embed = discord.Embed(
            title="🎲 hideout arcade Dice — You Won!",
            description=(
                f"👤 **You rolled:** `{p1}` + `{p2}` = **{p_total}**\n"
                f"🏠 **Dealer rolled:** `{d1}` + `{d2}` = **{d_total}**\n\n"
                f"🎉 You won **+{net_profit:,}** chips!{bonus_text}"
            ),
            color=0x2ECC71
        )
    elif p_total < d_total:
        embed = discord.Embed(
            title="🎲 hideout arcade Dice — You Lost!",
            description=(
                f"👤 **You rolled:** `{p1}` + `{p2}` = **{p_total}**\n"
                f"🏠 **Dealer rolled:** `{d1}` + `{d2}` = **{d_total}**\n\n"
                f"💸 You lost **{bet:,}** chips."
            ),
            color=0xE74C3C
        )
    else:
        await db.update_balance(ctx.author.id, bet)
        embed = discord.Embed(
            title="🎲 hideout arcade Dice — Tie!",
            description=(
                f"👤 **You rolled:** `{p1}` + `{p2}` = **{p_total}**\n"
                f"🏠 **Dealer rolled:** `{d1}` + `{d2}` = **{d_total}**\n\n"
                f"🤝 Push! Your **{bet:,}** chips were refunded."
            ),
            color=0x95A5A6
        )

    await msg.edit(embed=embed)

# BLACKJACK

def calculate_hand(hand):
    val = sum(hand)
    aces = hand.count(11)
    while val > 21 and aces > 0:
        val -= 10
        aces -= 1
    return val

def format_card(c):
    if c == 11: return "A"
    if c == 10: return random.choice(["10"])
    return str(c)

class BlackjackView(View):
    def __init__(self, user_id: int, bet: int, pet_id: str = "none"):
        super().__init__(timeout=60)
        self.user_id = user_id
        self.bet = bet
        self.pet_id = pet_id
        self.finished = False
        self.message = None
        self.deck = [2, 3, 4, 5, 6, 7, 8, 9, 10, 10, 10, 10, 11] * 4
        random.shuffle(self.deck)
        self.player_hand = [self.deck.pop(), self.deck.pop()]
        self.dealer_hand = [self.deck.pop(), self.deck.pop()]

    def make_embed(self, finished=False, status="", color=0x3498DB):
        p_val = calculate_hand(self.player_hand)
        p_str = " ".join(f"`[{format_card(c)}]`" for c in self.player_hand)

        if finished:
            d_val = calculate_hand(self.dealer_hand)
            d_str = " ".join(f"`[{format_card(c)}]`" for c in self.dealer_hand)
        else:
            d_val = "?"
            d_str = f"`[{format_card(self.dealer_hand[0])}]` `[ ? ]`"

        embed = discord.Embed(title="🃏 hideout arcade Blackjack (21)", color=color)
        embed.add_field(name=f"👤 Your Hand ({p_val})", value=p_str, inline=False)
        embed.add_field(name=f"🏠 Dealer Hand ({d_val})", value=d_str, inline=False)
        embed.add_field(name="💰 Wager", value=f"`{self.bet:,}` chips", inline=True)
        if status:
            embed.add_field(name="Result", value=status, inline=False)
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("This isn't your blackjack table!", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Hit", style=discord.ButtonStyle.green, emoji="🃏")
    async def hit(self, interaction: discord.Interaction, button: Button):
        if self.finished:
            return await interaction.response.defer()
        self.player_hand.append(self.deck.pop())
        p_val = calculate_hand(self.player_hand)

        if p_val > 21:
            self.finished = True
            for child in self.children:
                child.disabled = True
            embed = self.make_embed(
                finished=True,
                status=f"💥 **Bust!** You went over 21. Lost **{self.bet:,}** chips.",
                color=0xE74C3C
            )
            await interaction.response.edit_message(embed=embed, view=self)
            self.stop()
        else:
            embed = self.make_embed()
            await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Stand", style=discord.ButtonStyle.red, emoji="🛑")
    async def stand(self, interaction: discord.Interaction, button: Button):
        if self.finished:
            return await interaction.response.defer()
        self.finished = True
        for child in self.children:
            child.disabled = True

        while calculate_hand(self.dealer_hand) < 17:
            self.dealer_hand.append(self.deck.pop())

        p_val = calculate_hand(self.player_hand)
        d_val = calculate_hand(self.dealer_hand)

        if d_val > 21:
            total_win, bonus = apply_pet_bonus(self.bet, self.pet_id)
            await db.update_balance(self.user_id, self.bet + total_win)
            bonus_text = f"\n🐾 *{PETS[self.pet_id]['name']} Luck Bonus:* **+{bonus:,}** chips!" if bonus > 0 else ""
            status = f"🎉 **Dealer Busted ({d_val})!** You won **+{total_win:,}** chips!{bonus_text}"
            color = 0x2ECC71
        elif p_val > d_val:
            total_win, bonus = apply_pet_bonus(self.bet, self.pet_id)
            await db.update_balance(self.user_id, self.bet + total_win)
            bonus_text = f"\n🐾 *{PETS[self.pet_id]['name']} Luck Bonus:* **+{bonus:,}** chips!" if bonus > 0 else ""
            status = f"🎉 **You win!** ({p_val} vs {d_val}). Won **+{total_win:,}** chips!{bonus_text}"
            color = 0x2ECC71
        elif p_val < d_val:
            status = f"💸 **Dealer wins!** ({d_val} vs {p_val}). Lost **{self.bet:,}** chips."
            color = 0xE74C3C
        else:
            await db.update_balance(self.user_id, self.bet)
            status = f"🤝 **Push / Tie!** ({p_val} vs {d_val}). Bet refunded."
            color = 0x95A5A6

        embed = self.make_embed(finished=True, status=status, color=color)
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()

    async def on_timeout(self):
        if not self.finished and self.message:
            for child in self.children:
                child.disabled = True
            await db.update_balance(self.user_id, self.bet)
            embed = self.make_embed(
                finished=True,
                status="⌛ **Table Timed Out.** Your locked bet was refunded.",
                color=0x7F8C8D
            )
            try:
                await self.message.edit(embed=embed, view=self)
            except Exception:
                pass


@bot.hybrid_command(name="blackjack", aliases=["bj"], description="Play a game of 21 against the dealer")
@commands.cooldown(1, 5.0, commands.BucketType.user)
@app_commands.describe(bet="Amount of chips to wager")
async def blackjack(ctx: commands.Context, bet: int):
    if bet <= 0 or bet > MAX_BET:
        return await ctx.send(f"❌ Your bet must be between 1 and {MAX_BET:,} chips!", ephemeral=True)

    user_data = await db.get_user(ctx.author.id)
    if not await db.take_chips(ctx.author.id, bet):
        return await ctx.send(
            f"❌ You don't have enough chips! Current balance: **{user_data['balance']:,}**",
            ephemeral=True
        )

    pet_id = user_data["pet"]
    view = BlackjackView(ctx.author.id, bet, pet_id)

    if calculate_hand(view.player_hand) == 21:
        total_win, bonus = apply_pet_bonus(int(bet * 1.5), pet_id)
        await db.update_balance(ctx.author.id, bet + total_win)
        bonus_text = f"\n🐾 *{PETS[pet_id]['name']} Luck Bonus:* **+{bonus:,}** chips!" if bonus > 0 else ""
        embed = view.make_embed(
            finished=True,
            status=f"🔥 **NATURAL BLACKJACK!** You won **+{total_win:,}** chips!{bonus_text}",
            color=0xF1C40F
        )
        return await ctx.send(embed=embed)

    embed = view.make_embed()
    msg = await ctx.send(embed=embed, view=view)
    view.message = msg


# PLAYER VS PLAYER DUEL

class DuelView(View):
    def __init__(self, challenger: discord.Member, opponent: discord.Member, bet: int):
        super().__init__(timeout=60)
        self.challenger = challenger
        self.opponent = opponent
        self.bet = bet
        self.message = None
        self.answered = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.opponent.id:
            await interaction.response.send_message(
                "Only the challenged opponent can respond to this duel!", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="Accept Duel", style=discord.ButtonStyle.green, emoji="⚔️")
    async def accept(self, interaction: discord.Interaction, button: Button):
        if self.answered:
            return await interaction.response.defer()
        self.answered = True
        for child in self.children:
            child.disabled = True

        c_data = await db.get_user(self.challenger.id)
        o_data = await db.get_user(self.opponent.id)

        if c_data["balance"] < self.bet:
            embed = discord.Embed(
                title="⚔️ Duel Voided",
                description=f"{self.challenger.mention} no longer has enough chips to cover the `{self.bet:,}` wager!",
                color=0xE74C3C
            )
            return await interaction.response.edit_message(embed=embed, view=self)

        if o_data["balance"] < self.bet:
            embed = discord.Embed(
                title="⚔️ Duel Voided",
                description=f"{self.opponent.mention} doesn't have enough chips to accept the `{self.bet:,}` wager!",
                color=0xE74C3C
            )
            return await interaction.response.edit_message(embed=embed, view=self)

        c_roll = random.randint(1, 100)
        o_roll = random.randint(1, 100)
        while c_roll == o_roll:
            o_roll = random.randint(1, 100)

        if c_roll > o_roll:
            winner, loser = self.challenger, self.opponent
        else:
            winner, loser = self.opponent, self.challenger

        if not await db.take_chips(loser.id, self.bet):
            embed = discord.Embed(
                title="⚔️ Duel voided",
                description=f"{loser.mention} no longer has enough chips to cover the `{self.bet:,}` wager!",
                color=0xE74C3C
            )
            return await interaction.response.edit_message(embed=embed, view=self)
        await db.update_balance(winner.id, self.bet)

        embed = discord.Embed(
            title="⚔️ Duel Decided!",
            description=(
                f"🎲 **{self.challenger.display_name}** rolled: `{c_roll}`\n"
                f"🎲 **{self.opponent.display_name}** rolled: `{o_roll}`\n\n"
                f"👑 **{winner.mention}** wins the duel and claims **+{self.bet:,}** chips from {loser.mention}!"
            ),
            color=0x2ECC71
        )
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.red, emoji="🏳️")
    async def decline(self, interaction: discord.Interaction, button: Button):
        if self.answered:
            return await interaction.response.defer()
        self.answered = True
        for child in self.children:
            child.disabled = True
        embed = discord.Embed(
            title="🏳️ Duel Declined",
            description=f"{self.opponent.mention} backed down. No chips were exchanged.",
            color=0x95A5A6
        )
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        if self.message:
            embed = discord.Embed(
                title="⌛ Duel Expired",
                description=f"{self.opponent.mention} didn't respond in time. Challenge cancelled.",
                color=0x7F8C8D
            )
            try:
                await self.message.edit(embed=embed, view=self)
            except Exception:
                pass


@bot.hybrid_command(name="duel", aliases=["b"], description="Challenge another member to a high-stakes roll duel")
@app_commands.describe(opponent="Member you want to duel", bet="Amount of chips to wager")
async def duel(ctx: commands.Context, opponent: discord.Member, bet: int):
    if opponent.id == ctx.author.id:
        return await ctx.send("❌ You cannot duel yourself!", ephemeral=True)
    if opponent.bot:
        return await ctx.send("❌ You cannot duel bots!", ephemeral=True)
    if bet <= 0:
        return await ctx.send("❌ Bet must be greater than 0 chips!", ephemeral=True)

    challenger_data = await db.get_user(ctx.author.id)
    if challenger_data["balance"] < bet:
        return await ctx.send(
            f"❌ You don't have enough chips! Current balance: **{challenger_data['balance']:,}**",
            ephemeral=True
        )

    opponent_data = await db.get_user(opponent.id)
    if opponent_data["balance"] < bet:
        return await ctx.send(
            f"❌ {opponent.display_name} doesn't have enough chips for that wager (they have **{opponent_data['balance']:,}**).",
            ephemeral=True
        )

    view = DuelView(challenger=ctx.author, opponent=opponent, bet=bet)
    embed = discord.Embed(
        title="⚔️ A Challenger Has Appeared!",
        description=(
            f"{ctx.author.mention} challenged {opponent.mention} to a duel!\n\n"
            f"💰 **Stakes:** `{bet:,}` chips\n"
            f"⏳ {opponent.mention}, you have **60 seconds** to accept or decline."
        ),
        color=0xE67E22
    )
    msg = await ctx.send(content=opponent.mention, embed=embed, view=view)
    view.message = msg

# ERROR HANDLER 

@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.CommandOnCooldown):
        msg = f"⏳ Slow down! Please wait **{error.retry_after:.1f}s** before using this command again."
    elif isinstance(error, app_commands.MissingPermissions):
        msg = "❌ You don't have permission to use this command."
    else:
        print(f"Unhandled command error: {error}")
        msg = "❌ Something went wrong while running that command."

    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


# ADMIN ECONOMY COMMAND

@bot.hybrid_command(name="addchips", description="[Admin] Add chips to a user's balance")
@app_commands.describe(member="User to give chips to", amount="Number of chips to add")
@commands.has_permissions(administrator=True)
async def addchips(ctx: commands.Context, member: discord.Member, amount: int):
    if amount <= 0:
        return await ctx.send("❌ Amount must be greater than 0.", ephemeral=True)

    await ctx.defer()
    await db.update_balance(member.id, amount)
    user_data = await db.get_user(member.id)
    embed = discord.Embed(
        title="🛠️ Admin — Chips Added",
        description=f"Added **+{amount:,}** chips to {member.mention}.\nNew balance: **{user_data['balance']:,}** chips.",
        color=0x2ECC71
    )
    await ctx.send(embed=embed)


@bot.hybrid_command(name="removechips", description="[Admin] Remove chips from a user's balance")
@app_commands.describe(member="User to remove chips from", amount="Number of chips to remove")
@commands.has_permissions(administrator=True)
async def removechips(ctx: commands.Context, member: discord.Member, amount: int):
    if amount <= 0:
        return await ctx.send("❌ Amount must be greater than 0.", ephemeral=True)

    await ctx.defer()
    user_data = await db.get_user(member.id)
    deduct = min(amount, user_data["balance"])
    await db.update_balance(member.id, -deduct)
    new_data = await db.get_user(member.id)

    embed = discord.Embed(
        title="🛠️ Admin — Chips Removed",
        description=f"Removed **-{deduct:,}** chips from {member.mention}.\nNew balance: **{new_data['balance']:,}** chips.",
        color=0xE74C3C
    )
    await ctx.send(embed=embed)


@bot.hybrid_command(name="forcedraw", description="[Admin] Force the next lottery draw to run right away")
@commands.has_permissions(administrator=True)
async def forcedraw(ctx: commands.Context):
    bot.next_lottery_draw = int(time.time())
    await db.set_meta("next_lottery_draw", bot.next_lottery_draw)
    await ctx.send(
        "🎲 **Forced draw scheduled!** Your `lottery_loop` will execute the draw on its next tick (within ~60 seconds).",
        ephemeral=True
    )


# WORK 

WORK_COOLDOWN = 3600  # 1 hour
WORK_JOBS = [
    "restocked the neon arcade cabinets",
    "polished the lucky slot reels",
    "dealt a high-stakes blackjack table",
    "fixed a jammed claw machine",
    "counted chips in the VIP vault",
    "swept confetti off the jackpot stage",
]

@bot.hybrid_command(name="work", aliases=["w"], description="Work a shift at Hideout Arcade to earn chips (1h cooldown)")
async def work(ctx: commands.Context):
    await ctx.defer()
    now = int(time.time())
    uid = ctx.author.id

    last_raw = await db.get_meta(f"work_last_{uid}")
    last_work = int(last_raw) if last_raw else 0
    if now - last_work < WORK_COOLDOWN:
        next_time = last_work + WORK_COOLDOWN
        return await ctx.send(
            f"⏳ You're on break! You can work again <t:{next_time}:R>.",
            ephemeral=True,
        )

    if not await db.claim_work(uid,now, WORK_COOLDOWN):
        return await ctx.send("⏳ you're on break! You can work again later.", ephemeral=True)
    payout = random.randint(100, 280)
    job = random.choice(WORK_JOBS)
    await db.update_balance(uid, payout)
    user_data = await db.get_user(uid)

    embed = discord.Embed(
        title="💼 Shift Complete!",
        description=(
            f"You **{job}** and earned **+{payout:,}** chips.\n\n"
            f"💰 New Balance: **{user_data['balance']:,}** chips"
        ),
        color=0x2ECC71,
    )
    await ctx.send(embed=embed)

# SPONSOR HEIST 

SPONSOR_COST = 1000

@bot.hybrid_command(name="sponsorheist", aliases=["sponser"], description="Pay 1,000 chips to trigger a server-wide chip drop!")
async def sponsorheist(ctx: commands.Context):
    await ctx.defer()
    uid = ctx.author.id
    user_data = await db.get_user(uid)

    if not await db.take_chips(uid, SPONSOR_COST):
        return await ctx.send(
            f"❌ You need **{SPONSOR_COST:,}** chips to sponsor a heist drop (you have **{user_data['balance']:,}**).",
            ephemeral=True,
        )

    reward = random.randint(400, 900)

    class HeistDropView(View):
        def __init__(self):
            super().__init__(timeout=60)
            self.claimed = False

        @discord.ui.button(label="Claim Crate!", style=discord.ButtonStyle.success, emoji="💰")
        async def claim(self, btn_interaction: discord.Interaction, button: Button):
            if self.claimed:
                return await btn_interaction.response.send_message(
                    "Too slow! Someone already grabbed this crate.", ephemeral=True
                )
            self.claimed = True
            button.disabled = True
            await db.update_balance(btn_interaction.user.id, reward)
            await btn_interaction.response.edit_message(
                content=f"🎉 {btn_interaction.user.mention} grabbed the sponsored crate for **{reward:,}** chips!",
                view=self,
            )

    embed = discord.Embed(
        title="🚨 Sponsored Heist Drop!",
        description=(
            f"{ctx.author.mention} dropped a **{reward:,}-chip** crate for the server!\n"
            "First person to click **Claim Crate!** wins it."
        ),
        color=0xF1C40F,
    )
    await ctx.send(embed=embed, view=HeistDropView())


if __name__ == "__main__":
    bot.run(TOKEN)
