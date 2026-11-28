from redbot.core.bot import Red

from .nba import NBA

__red_end_user_data_statement__ = (
    "This cog stores optional server timezone configuration. "
    "It does not persistently store data about individual end users."
)


async def setup(bot: Red):
    await bot.add_cog(NBA(bot))
