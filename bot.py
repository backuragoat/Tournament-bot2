import discord
from discord import app_commands
from discord.ext import commands
import os
import asyncio

# ==========================================
# ⚙️ SYSTEM SETUP & CONFIGURATION
# ==========================================

intents = discord.Intents.default()
intents.members = True
intents.message_content = True

class TournamentBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents)
        
    async def setup_hook(self):
        # FIX 1: Sync commands WITHOUT awaiting here to avoid blocking startup.
        # Instead we sync inside on_ready so the bot is fully connected first.
        pass

bot = TournamentBot()

# Global variables for managing active match details
active_registrations = []
match_type = "Solo"
current_game_file = ""  
tournament_channel_id = None  

def get_next_game_file():
    """Scans the local directory to auto-increment file names (game1.txt, game2.txt, etc.)"""
    counter = 1
    while True:
        filename = f"game{counter}.txt"
        if not os.path.exists(filename):
            return filename
        counter += 1

# ==========================================
# 🔐 SECTION A: USER VERIFICATION SYSTEM
# ==========================================

class VerificationModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Server Account Verification")
        
        self.ign = discord.ui.TextInput(
            label="Free Fire In-Game Name (IGN)", 
            placeholder="Enter your exact FF name...", 
            required=True
        )
        self.add_item(self.ign)
        
        self.phone = discord.ui.TextInput(
            label="Phone Number / WhatsApp", 
            placeholder="e.g., +91 XXXXX XXXXX", 
            min_length=10,
            max_length=15,
            required=True
        )
        self.add_item(self.phone)

    async def on_submit(self, interaction: discord.Interaction):
        # FIX 2: Defer immediately so Discord knows we received the interaction
        # before we do any slow role/channel operations.
        await interaction.response.defer(ephemeral=True)

        # FIX 3: Role name in the error message was "⚔️ Member" but the lookup
        # searched for "🗡️ Member". Unified both to "🗡️ Member" so they match.
        member_role = discord.utils.get(interaction.guild.roles, name="🗡️ Member")
        
        if member_role is None:
            await interaction.followup.send(
                "⚠️ Error: Could not find a role named '🗡️ Member' in server settings.\n"
                "Make sure the role exists with that exact name (including the emoji)!",
                ephemeral=True
            )
            return

        try:
            await interaction.user.add_roles(member_role)
            
            welcome_channel = discord.utils.get(interaction.guild.text_channels, name="👋-welcome")
            if welcome_channel:
                welcome_embed = discord.Embed(
                    title="🎉 New Member Verified!",
                    description=f"Welcome {interaction.user.mention} to the server!\n🔹 **IGN:** `{self.ign.value}`",
                    color=discord.Color.from_rgb(124, 252, 0)
                )
                welcome_embed.set_thumbnail(url=interaction.user.display_avatar.url)
                await welcome_channel.send(embed=welcome_embed)
            
            log_channel = discord.utils.get(interaction.guild.text_channels, name="verify-logs")
            if log_channel:
                await log_channel.send(
                    f"📝 **New Verification:** {interaction.user.mention}\n"
                    f"🔹 **IGN:** `{self.ign.value}`\n"
                    f"📞 **Phone:** `{self.phone.value}`"
                )

            await interaction.followup.send(
                f"✅ Thank you `{self.ign.value}`! You have been verified successfully.", 
                ephemeral=True
            )
            
        except discord.Forbidden:
            await interaction.followup.send(
                "❌ Permission Error: My bot role is placed too low in your role hierarchy.\n"
                "Go to Server Settings → Roles and drag the bot's role above '🗡️ Member'.",
                ephemeral=True
            )

class VerificationView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Verify Account", style=discord.ButtonStyle.green, custom_id="verify_account_btn")
    async def verify_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(VerificationModal())

@bot.tree.command(name="setup_verification", description="Spawns the permanent verification landing card.")
@app_commands.checks.has_permissions(administrator=True)
async def setup_verification(interaction: discord.Interaction):
    # defer() FIRST — this instantly tells Discord we received the interaction
    # and buys us unlimited time to do the follow-up channel send.
    await interaction.response.defer(ephemeral=True)
    embed = discord.Embed(
        title="🛡️ SERVER ACCOUNT VERIFICATION",
        description="Welcome! Click the **Verify Account** button below to verify your details and unlock the server chats.",
        color=discord.Color.green()
    )
    embed.set_footer(text="Secured by Bac X Dex Bot")
    await interaction.channel.send(embed=embed, view=VerificationView())
    await interaction.followup.send("✅ Verification panel deployed!", ephemeral=True)


# ==========================================
# 🎮 SECTION B: TOURNAMENT REGISTRATION SYSTEM
# ==========================================

class TeamRegistrationModal(discord.ui.Modal):
    def __init__(self, mode):
        super().__init__(title=f"{mode} Team Registration")
        self.mode = mode
        
        self.ign = discord.ui.TextInput(
            label="Your In-Game Name (IGN)", 
            placeholder="Enter your main game name...", 
            required=True
        )
        self.add_item(self.ign)
        
        if mode in ["Duo", "Squad"]:
            self.teammates = discord.ui.TextInput(
                label="Teammate Name(s)", 
                style=discord.TextStyle.long,
                placeholder="Duo: Enter 1 teammate\nSquad: Enter 3 teammates (separated by commas)",
                required=True
            )
            self.add_item(self.teammates)

    async def on_submit(self, interaction: discord.Interaction):
        # FIX 5: Defer immediately before doing file I/O and channel API calls.
        await interaction.response.defer(ephemeral=True)

        global current_game_file, tournament_channel_id
        leader = interaction.user.name  
        ign_name = self.ign.value
        
        if self.mode == "Solo":
            entry_display = f"👤 {interaction.user.mention} (IGN: {ign_name})"
            file_line = f"Solo Player: {leader} | IGN: {ign_name}\n"
        else:
            # FIX 6: self.teammates only exists when mode is Duo/Squad.
            # Added a safe getattr fallback to prevent AttributeError on Solo.
            team_members = getattr(self, 'teammates', None)
            team_members = team_members.value if team_members else "N/A"
            entry_display = f"👥 Team Leader: {interaction.user.mention} (IGN: {ign_name}) | Members: [{team_members}]"
            file_line = f"Team Leader: {leader} | IGN: {ign_name} | Teammates: [{team_members}]\n"
            
        active_registrations.append(entry_display)
        
        if current_game_file:
            with open(current_game_file, "a", encoding="utf-8") as file:
                file.write(file_line)
            
        if tournament_channel_id:
            match_chat = interaction.guild.get_channel(tournament_channel_id)
            if match_chat:
                await match_chat.set_permissions(
                    interaction.user, 
                    read_messages=True, 
                    send_messages=True
                )
                await match_chat.send(
                    f"👋 {interaction.user.mention} (`{ign_name}`) has registered and entered this lobby!"
                )

        await interaction.followup.send(
            f"✅ Registration successful! You have been added to the match text channel.", 
            ephemeral=True
        )

class TournamentRegistrationView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Enter Tournament", style=discord.ButtonStyle.green, custom_id="enter_tourney_btn")
    async def enter_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        modal = TeamRegistrationModal(mode=match_type)
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="View Joined Players", style=discord.ButtonStyle.blurple, custom_id="view_players_btn")
    async def view_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not active_registrations:
            await interaction.response.send_message("❌ No players have joined yet!", ephemeral=True)
            return
            
        player_list = "\n".join(active_registrations)
        embed = discord.Embed(
            title=f"📋 Registered Teams ({match_type})",
            description=player_list,
            color=discord.Color.blue()
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


# ==========================================
# 🛠️ SECTION C: MATCH CONFIGURATION MENU
# ==========================================

class ModeSelectionView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=60)

    async def handle_setup(self, interaction: discord.Interaction, selected_mode: str):
        global match_type, active_registrations, current_game_file, tournament_channel_id

        # FIX 7: THE MAIN FIX — defer() must be the VERY FIRST thing called.
        # This immediately tells Discord "we got your message, give us more time"
        # and completely eliminates the 10062 Unknown Interaction / timeout error.
        await interaction.response.defer(ephemeral=True)

        match_type = selected_mode
        active_registrations = []
        
        current_game_file = get_next_game_file()
        match_number = "".join(filter(str.isdigit, current_game_file))
        
        with open(current_game_file, "w", encoding="utf-8") as file:
            file.write(f"=== TOURNAMENT ROSTER FOR {match_type.upper()} ===\n\n")
        
        overrides = {
            interaction.guild.default_role: discord.PermissionOverwrite(read_messages=False),
            interaction.guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True)
        }
        
        # FIX 8: The kwarg was "overrides" but discord.py expects "overwrites".
        new_chat = await interaction.guild.create_text_channel(
            name=f"🏆┃match-{match_number}-chat",
            overwrites=overrides,
            topic=f"Official temporary text room for Match {match_number} ({match_type} Mode)."
        )
        tournament_channel_id = new_chat.id
        
        await new_chat.send(
            f"🔒 **Welcome to the Private Match {match_number} Chat Room!**\n"
            f"Only registered competitors can see this room. "
            f"Match admins will announce custom room keys here."
        )

        embed = discord.Embed(
            title=f"🔥 FREE FIRE {match_type.upper()} TOURNAMENT STARTED! 🔥",
            description=(
                "Click the **Enter Tournament** button below to register your "
                "team details before slots fill up!"
            ),
            color=discord.Color.from_rgb(255, 69, 0)
        )
        embed.add_field(name="Mode Selected", value=f"🏆 {match_type}", inline=True)
        embed.add_field(name="Roster File", value=f"💾 `{current_game_file}`", inline=True)
        embed.add_field(name="Locked Roster Lounge", value=f"💬 {new_chat.mention}", inline=True)
        embed.set_footer(text="Managed by Bac X Dex Administration")

        await interaction.channel.send(content="@everyone New tournament match is open!")
        await interaction.channel.send(embed=embed, view=TournamentRegistrationView())
        
        # FIX 9: Use delete_original_response() via followup after a defer,
        # not delete_original_response() on the raw interaction (that only
        # works after send_message, not after defer).
        await interaction.delete_original_response()

    @discord.ui.button(label="Solo Match", style=discord.ButtonStyle.blurple)
    async def solo_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_setup(interaction, "Solo")

    @discord.ui.button(label="Duo Match", style=discord.ButtonStyle.blurple)
    async def duo_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_setup(interaction, "Duo")

    @discord.ui.button(label="Squad Match", style=discord.ButtonStyle.blurple)
    async def squad_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_setup(interaction, "Squad")


@bot.tree.command(name="tournament_start", description="Launches the match initialization utility controller.")
@app_commands.checks.has_permissions(administrator=True)
async def tournament_start(interaction: discord.Interaction):
    # FIX 10: This one is already a direct send_message (fast, no heavy work)
    # so it's fine. Just kept as-is — this was NOT the broken command itself.
    await interaction.response.send_message(
        content="⚙️ **Select the structural match layout to generate the panel:**", 
        view=ModeSelectionView(), 
        ephemeral=True
    )


# ==========================================
# 🛰️ SYSTEM STARTUP HANDSHAKE
# ==========================================

@bot.event
async def on_ready():
    # FIX 11: Sync commands here instead of setup_hook.
    # on_ready fires AFTER the bot is fully connected, so the sync succeeds
    # immediately and doesn't delay command availability on first load.
    try:
        synced = await bot.tree.sync()
        print(f"✅ Synced {len(synced)} slash command(s).")
    except Exception as e:
        print(f"❌ Failed to sync commands: {e}")

    print(f"✅ Logged in successfully as {bot.user.name}!")

import os
bot.run(os.environ.get("TOKEN"))