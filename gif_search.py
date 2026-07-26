import discord
from discord.ext import commands
import aiohttp
import os
from typing import List, Optional

class GifPaginationView(discord.ui.View):
    def __init__(self, gifs: List[dict], query: str, user_id: int):
        super().__init__()
        self.gifs = gifs
        self.query = query
        self.current_index = 0
        self.user_id = user_id
        self.message = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Only allow the user who initiated the search to use the buttons"""
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                "You didn't search for this gif, use `.gif <search>` to search yourself!",
                ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="⬅️ Previous", style=discord.ButtonStyle.blurple)
    async def previous_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_index > 0:
            self.current_index -= 1
            await self.update_gif_display(interaction)
        else:
            await interaction.response.defer()

    @discord.ui.button(label="Next ➡️", style=discord.ButtonStyle.blurple)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_index < len(self.gifs) - 1:
            self.current_index += 1
            await self.update_gif_display(interaction)
        else:
            await interaction.response.defer()

    @discord.ui.button(label="🗑️ Delete", style=discord.ButtonStyle.red)
    async def delete_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        if self.message:
            await self.message.delete()

    async def update_gif_display(self, interaction: discord.Interaction):
        gif = self.gifs[self.current_index]
        embed = discord.Embed(
            title=f"GIF Search: {self.query}",
            color=discord.Color.purple()
        )
        embed.set_image(url=gif['image_url'])
        embed.set_footer(text=f"Showing {self.current_index + 1}/{len(self.gifs)} results • Powered by Giphy")
        
        await interaction.response.edit_message(embed=embed, view=self)


async def search_giphy(query: str, limit: int = 10) -> Optional[List[dict]]:
    """Search for gifs on Giphy using the public API"""
    # You can get a free API key from https://developers.giphy.com/
    api_key = os.getenv('GIPHY_API_KEY', 'dc6zaTOxFJmzC')  # Public beta key (limited)
    
    url = "https://api.giphy.com/v1/gifs/search"
    params = {
        'q': query,
        'limit': limit,
        'api_key': api_key,
        'rating': 'g'  # General audiences
    }
    
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, params=params) as response:
                if response.status == 200:
                    data = await response.json()
                    gifs = []
                    for gif in data.get('data', []):
                        gifs.append({
                            'id': gif['id'],
                            'title': gif.get('title', 'Untitled'),
                            'url': gif['url'],
                            'image_url': gif['images']['fixed_height']['url']
                        })
                    return gifs if gifs else None
                else:
                    return None
    except Exception as e:
        print(f"Error searching Giphy: {e}")
        return None


def setup_gif_command(bot: commands.Bot):
    @bot.tree.command(name="gif", description="Search for a gif on Giphy")
    @discord.app_commands.allowed_installs(guilds=True, users=True)
    @discord.app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def gif(interaction: discord.Interaction, query: str):
        """Search for a gif on Giphy and display it with navigation buttons"""
        # Make the command deferred so we have time to search
        await interaction.response.defer(ephemeral=True)
        
        # Search for gifs
        gifs = await search_giphy(query)
        
        if not gifs:
            await interaction.followup.send(f"No gifs found for '{query}'", ephemeral=True)
            return
        
        # Create the embed for the first gif
        gif = gifs[0]
        embed = discord.Embed(
            title=f"GIF Search: {query}",
            color=discord.Color.purple()
        )
        embed.set_image(url=gif['image_url'])
        embed.set_footer(text=f"Showing 1/{len(gifs)} results • Powered by Giphy")
        
        # Create the view with buttons
        view = GifPaginationView(gifs, query, interaction.user.id)
        
        # Send the message with the raw link as text for easy copying
        message = await interaction.followup.send(
            content=f"{gif['url']}",
            embed=embed,
            view=view,
            ephemeral=True
        )
        view.message = message
