from redbot.core.bot import Red

from .scamshield import ScamShield

__red_end_user_data_statement__ = (
    "This cog stores server configuration (action, log channel, custom whitelists and blacklists). "
    "It does not persistently store data about individual end users."
)


async def setup(bot: Red):
    await bot.add_cog(ScamShield(bot))
