import asyncio
import datetime
import logging
import re
import time
import unicodedata
from typing import Optional, Set, Tuple, Union
from urllib.parse import urlparse

import aiohttp
import discord
from discord.ext import tasks
from redbot.core import commands, Config
from redbot.core.bot import Red

log = logging.getLogger("red.gnet-cogs.scamshield")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36"
)
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=15, connect=5, sock_read=10)

# Default phishing blocklist feed (OpenPhish Pi-hole format)
DEFAULT_THREAT_FEEDS = [
    "https://raw.githubusercontent.com/invisiblethreat/openphish-pihole/main/openphish.txt",
]

# Unicode homoglyph / lookalike character translation table
HOMOGLYPH_TABLE = str.maketrans(
    {
        "а": "a", "с": "c", "е": "e", "о": "o", "р": "p", "ѕ": "s",
        "х": "x", "у": "y", "і": "i", "ј": "j", "ԁ": "d", "ԛ": "q",
        "ԝ": "w", "ѵ": "v", "ո": "n", "ս": "u", "г": "r", "ӏ": "l",
        # Zero-width & invisible characters
        "\u200b": "", "\u200c": "", "\u200d": "", "\ufeff": "", "\u00ad": "",
    }
)

# Legitimate domains for major impersonated brands
LEGITIMATE_DOMAINS = {
    # Discord
    "discord.com",
    "discord.gg",
    "discordapp.com",
    "discord.media",
    "discordapp.net",
    "discord.gift",
    "discordstatus.com",
    "discord.co",
    "discord.design",
    "discord.dev",
    "discord.events",
    # Steam / Valve
    "steamcommunity.com",
    "steampowered.com",
    "steamgames.com",
    "valvesoftware.com",
    "steam-chat.com",
    # Telegram
    "telegram.org",
    "t.me",
    "telegram.me",
    # Crypto / Wallets / Marketplaces
    "metamask.io",
    "phantom.app",
    "opensea.io",
    "uniswap.org",
    "binance.com",
    "coinbase.com",
    "coingecko.com",
    "dexscreener.com",
    # Tech / Social
    "github.com",
    "gitlab.com",
    "google.com",
    "youtube.com",
    "twitter.com",
    "x.com",
    "reddit.com",
    "twitch.tv",
    "spotify.com",
    "apple.com",
    "microsoft.com",
}

# Targeted brand typosquatting & phishing patterns (avoiding false positives on legitimate brand mentions)
BRAND_PATTERNS = [
    re.compile(r"discor[a-ce-z0-9]", re.IGNORECASE),
    re.compile(r"dlscord", re.IGNORECASE),
    re.compile(r"disc0rd", re.IGNORECASE),
    re.compile(r"discrod", re.IGNORECASE),
    re.compile(r"discord-?(?:nitro|gift|app|airdrop|boost|drop|giveaway|steam)", re.IGNORECASE),
    re.compile(r"nitro[a-z0-9\-]*gift", re.IGNORECASE),
    re.compile(r"gift[a-z0-9\-]*nitro", re.IGNORECASE),
    re.compile(r"claim[a-z0-9\-]*nitro", re.IGNORECASE),
    re.compile(r"free[a-z0-9\-]*nitro", re.IGNORECASE),
    re.compile(r"steamcomm[a-tv-z0-9]", re.IGNORECASE),
    re.compile(r"steamcommunnity", re.IGNORECASE),
    re.compile(r"steancomm", re.IGNORECASE),
    re.compile(r"stearncomm", re.IGNORECASE),
    re.compile(r"steam-?(?:nitro|gift|tradeoffer)", re.IGNORECASE),
    re.compile(r"tradeoffer[a-z0-9\-]*steam", re.IGNORECASE),
]

# Seed of known phishing domains (available immediately on startup)
SEED_THREAT_DOMAINS = {
    "discorcl.gift",
    "dlscord.gift",
    "discord-nitro.xyz",
    "discorcd.gift",
    "discort.gift",
    "discord-app.net",
    "discord-gifts.com",
    "discorcl-app.com",
    "nitro-discord.app",
    "steamcommunnity.com",
    "steamcommunitys.com",
    "steancommunity.com",
    "stearncommunity.com",
    "steam-nitro.com",
    "discord-airdrop.com",
    "nitro-drop.info",
    "discord-boost.xyz",
    "free-nitro.site",
    "clalmnitro.com",
    "dlscord-nitro.com",
}

URL_REGEX = re.compile(
    r"(?:https?://|www\.)[^\s<>()\"']+|[a-zA-Z0-9][-a-zA-Z0-9]{0,62}(?:\.[a-zA-Z0-9][-a-zA-Z0-9]{0,62})*\.(?:com|net|org|xyz|top|gift|click|site|online|fun|club|ru|cn|info|space|link|buzz|icu|shop|app|live|vip|work|gq|cf|ml|tk|ga|rest|monster|lol|io|me|gg|co|cc|tv|pro|dev|ai|store|biz|us|su|to|ly|bit|in|uk|de)\b",
    re.IGNORECASE,
)


class ScamShield(commands.Cog):
    """Real-time anti-phishing, scam protection, and malicious URL shield."""

    __author__ = "zigagrcar"
    __version__ = "1.0.0"
    __red_end_user_data_statement__ = (
        "This cog stores server configuration (action, log channel, custom whitelists and blacklists). "
        "It does not persistently store data about individual end users."
    )

    def __init__(self, bot: Red):
        self.bot = bot
        self.session = aiohttp.ClientSession(headers={"User-Agent": USER_AGENT})

        self.config = Config.get_conf(self, identifier=8675309002, force_registration=True)

        default_guild = {
            "enabled": True,
            "action": "delete",  # delete, timeout, kick, ban, log_only
            "timeout_minutes": 60,
            "log_channel": None,
            "notify_channel": True,
            "custom_blacklist": [],
            "whitelist": [],
            "ignore_roles": [],
            "scan_edits": True,
            "stats_blocked": 0,
        }

        default_global = {
            "feed_urls": DEFAULT_THREAT_FEEDS,
            "update_interval_hours": 6,
        }

        self.config.register_guild(**default_guild)
        self.config.register_global(**default_global)

        # In-memory threat domain database
        self._threat_domains: Set[str] = set(SEED_THREAT_DOMAINS)
        self._last_feed_update: Optional[float] = None

        self.feed_update_loop.start()

    async def cog_unload(self):
        self.feed_update_loop.cancel()
        await self.session.close()

    async def red_delete_data_for_user(self, *, requester: str, user_id: int) -> None:
        """Nothing to delete — this cog does not store personal user data."""
        return

    # -------------------------------------------------------------------------
    # Threat Feed Management
    # -------------------------------------------------------------------------

    @tasks.loop(hours=6)
    async def feed_update_loop(self):
        """Periodically download and update threat feeds."""
        await self._sync_threat_feeds()

    @feed_update_loop.before_loop
    async def before_feed_update_loop(self):
        await self.bot.wait_until_red_ready()
        interval_hours = await self.config.update_interval_hours()
        if interval_hours and interval_hours != 6:
            self.feed_update_loop.change_interval(hours=interval_hours)

    async def _sync_threat_feeds(self) -> int:
        """Fetch phishing domain feeds and merge into in-memory threat database."""
        feed_urls = await self.config.feed_urls()
        new_domains: Set[str] = set(SEED_THREAT_DOMAINS)

        for url in feed_urls:
            try:
                async with self.session.get(url, timeout=REQUEST_TIMEOUT) as resp:
                    if resp.status == 200:
                        content_type = resp.headers.get("Content-Type", "")
                        if "json" in content_type or url.endswith(".json"):
                            try:
                                data = await resp.json(content_type=None)
                                if isinstance(data, list):
                                    for idx, item in enumerate(data):
                                        if isinstance(item, str):
                                            domain = self._clean_domain(item)
                                            if domain:
                                                new_domains.add(domain)
                                        if idx % 5000 == 4999:
                                            await asyncio.sleep(0)
                            except Exception as je:
                                log.debug(f"Failed to parse JSON feed {url}: {je}")
                        else:
                            text = await resp.text()
                            for idx, line in enumerate(text.splitlines()):
                                line = line.strip()
                                if line and not line.startswith("#"):
                                    domain = self._clean_domain(line)
                                    if domain:
                                        new_domains.add(domain)
                                if idx % 5000 == 4999:
                                    await asyncio.sleep(0)
            except Exception as e:
                log.warning(f"Failed to fetch threat feed {url}: {e}")

        if len(new_domains) > len(SEED_THREAT_DOMAINS):
            self._threat_domains = new_domains
            self._last_feed_update = time.time()
            log.info(f"ScamShield threat database updated: {len(self._threat_domains):,} domains loaded.")
        return len(self._threat_domains)

    # -------------------------------------------------------------------------
    # Domain Normalization & Detection Engine
    # -------------------------------------------------------------------------

    def _clean_domain(self, raw: str) -> Optional[str]:
        """Normalize and strip protocols, paths, ports, userinfo, hosts prefixes, and adblock syntax."""
        raw = raw.strip().lower()
        if not raw or raw.startswith(("#", "!", ";", "//", "@@")):
            return None

        # Skip adblock regex or wildcard rules
        if (raw.startswith("/") and raw.endswith("/")) or "*" in raw:
            return None

        # Strip hosts file prefixes (e.g., "127.0.0.1 domain.com" or "0.0.0.0 domain.com")
        if raw.startswith(("127.0.0.1", "0.0.0.0")):
            parts = raw.split()
            if len(parts) >= 2:
                raw = parts[1]
            else:
                return None

        # Strip adblock syntax: ||example.com^$all -> example.com
        is_adblock = raw.startswith("||") or "^" in raw or "$" in raw
        if raw.startswith("||"):
            raw = raw[2:]
        if "^" in raw:
            raw = raw.split("^")[0]
        if "$" in raw:
            raw = raw.split("$")[0]

        # Skip path-specific adblock rules (e.g., ||example.com/ads.js)
        if is_adblock and "/" in raw:
            return None

        if not raw.startswith(("http://", "https://")):
            raw = "http://" + raw
        try:
            parsed = urlparse(raw)
            host = parsed.hostname or ""
            host = host.strip(".,!?;:]\"'")
            if not host:
                return None
            # Decode Punycode / IDNA first, then normalize any revealed Unicode homoglyphs
            try:
                host = host.encode("ascii").decode("idna").lower()
            except Exception:
                pass
            host = self._normalize_homoglyphs(host).strip(".")
            return host if "." in host else None
        except Exception:
            return None

    def _normalize_homoglyphs(self, text: str) -> str:
        """Normalize common Unicode lookalike/Cyrillic characters, zero-width chars, and diacritics."""
        text = unicodedata.normalize("NFKD", text)
        text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
        return text.translate(HOMOGLYPH_TABLE)

    def _extract_domains_from_text(self, text: str) -> Set[str]:
        """Extract all potential domains and hostnames from message text."""
        normalized_text = self._normalize_homoglyphs(text)
        matches = URL_REGEX.findall(normalized_text)
        domains = set()

        for match in matches:
            cleaned = self._clean_domain(match)
            if cleaned:
                domains.add(cleaned)

        return domains

    def _is_legitimate_domain(self, domain: str) -> bool:
        """Check if domain is a legitimate known service or subdomain."""
        for legit in LEGITIMATE_DOMAINS:
            if domain == legit or domain.endswith("." + legit):
                return True
        return False

    def check_domain_threat(
        self, domain: str, guild_whitelist: Set[str], guild_blacklist: Set[str]
    ) -> Tuple[bool, Optional[str]]:
        """Evaluate a domain against the threat engine.

        Returns (is_threat, reason).
        """
        domain = domain.lower().strip(".")

        # 1. Guild Whitelist Override
        if domain in guild_whitelist or any(domain.endswith("." + w) for w in guild_whitelist):
            return False, None

        # 2. Guild Custom Blacklist
        if domain in guild_blacklist or any(domain.endswith("." + b) for b in guild_blacklist):
            return True, "Custom Server Blacklist"

        # 3. Legitimate Domain Safe Check
        if self._is_legitimate_domain(domain):
            return False, None

        # 4. Known Threat Feed Database Check
        if domain in self._threat_domains:
            return True, "Known Phishing Database"

        # Check parent domains (e.g., a.b.evil.github.io -> b.evil.github.io -> evil.github.io -> github.io)
        parts = domain.split(".")
        for i in range(1, len(parts) - 1):
            parent = ".".join(parts[i:])
            if parent in self._threat_domains:
                return True, "Known Phishing Database (Parent Domain)"

        # 5. Deceptive Brand Typosquatting Heuristics
        for pattern in BRAND_PATTERNS:
            if pattern.search(domain):
                return True, "Deceptive Brand Typosquatting / Impersonation"

        return False, None

    # -------------------------------------------------------------------------
    # Message Inspection & Moderation Action
    # -------------------------------------------------------------------------

    async def _handle_message_scan(self, message: discord.Message, *, is_edit: bool = False) -> None:
        if not message.guild or message.author.bot or message.webhook_id:
            return

        guild = message.guild
        author = message.author

        # Check if user has permission bypass
        if isinstance(author, discord.Member):
            if author == guild.owner or author.guild_permissions.administrator:
                return
            if author.guild_permissions.manage_guild:
                return

        guild_config = await self.config.guild(guild).all()
        if not guild_config["enabled"]:
            return
        if is_edit and not guild_config["scan_edits"]:
            return

        # Check ignored roles
        if isinstance(author, discord.Member):
            user_role_ids = {r.id for r in author.roles}
            if any(role_id in user_role_ids for role_id in guild_config["ignore_roles"]):
                return

        domains = self._extract_domains_from_text(message.content)
        if not domains:
            return

        whitelist = set(guild_config["whitelist"])
        blacklist = set(guild_config["custom_blacklist"])

        flagged_threats = []
        for domain in domains:
            is_threat, reason = self.check_domain_threat(domain, whitelist, blacklist)
            if is_threat:
                flagged_threats.append((domain, reason))

        if not flagged_threats:
            return

        # Threat detected! Execute moderation action
        flagged_domain, reason = flagged_threats[0]
        action = guild_config["action"]
        timeout_minutes = guild_config["timeout_minutes"]

        # Increment stats atomically
        async with self.config.guild(guild).stats_blocked.get_lock():
            current_blocked = await self.config.guild(guild).stats_blocked()
            await self.config.guild(guild).stats_blocked.set(current_blocked + 1)

        action_summary = "Logged Only"

        # 1. Enforcement Action
        if action == "delete":
            try:
                await message.delete()
                action_summary = "Message Deleted"
            except (discord.Forbidden, discord.NotFound):
                action_summary = "Message Delete Failed (Missing Permissions)"

        elif action == "timeout" and isinstance(author, discord.Member):
            try:
                await message.delete()
            except (discord.Forbidden, discord.NotFound):
                pass
            try:
                until = discord.utils.utcnow() + datetime.timedelta(minutes=timeout_minutes)
                await author.timeout(until, reason=f"ScamShield: Posted phishing link ({flagged_domain})")
                action_summary = f"Message Deleted & User Timed Out ({timeout_minutes}m)"
            except (discord.Forbidden, discord.HTTPException):
                action_summary = "Message Deleted (Timeout Failed: Missing Permissions)"

        elif action == "kick" and isinstance(author, discord.Member):
            try:
                await message.delete()
            except (discord.Forbidden, discord.NotFound):
                pass
            try:
                await author.kick(reason=f"ScamShield: Posted phishing link ({flagged_domain})")
                action_summary = "Message Deleted & User Kicked"
            except (discord.Forbidden, discord.HTTPException):
                action_summary = "Message Deleted (Kick Failed: Missing Permissions)"

        elif action == "ban" and isinstance(author, discord.Member):
            try:
                await author.ban(
                    reason=f"ScamShield: Posted phishing link ({flagged_domain})",
                    delete_message_seconds=86400,
                )
                action_summary = "User Banned & Messages Purged"
            except (discord.Forbidden, discord.HTTPException):
                try:
                    await message.delete()
                except (discord.Forbidden, discord.NotFound):
                    pass
                action_summary = "Ban Failed (Missing Permissions)"

        # 2. Channel Warning Notification
        if guild_config["notify_channel"] and action != "log_only":
            try:
                warning_msg = (
                    f"⚠️ {author.mention}, your message was removed because it contained a "
                    "flagged scam or phishing link."
                )
                await message.channel.send(warning_msg, delete_after=10)
            except (discord.Forbidden, discord.HTTPException):
                pass

        # 3. ModLog Alert Embed
        log_channel_id = guild_config["log_channel"]
        if log_channel_id:
            log_channel = guild.get_channel_or_thread(log_channel_id)
            if log_channel:
                perms = log_channel.permissions_for(guild.me)
                if not (perms.send_messages and perms.embed_links):
                    log_channel = None
            if log_channel:
                embed = discord.Embed(
                    title="🛡️ ScamShield — Phishing Threat Intercepted",
                    color=discord.Color.red(),
                    timestamp=discord.utils.utcnow(),
                )
                embed.add_field(name="User", value=f"{author.mention} (`{author.name}` / `{author.id}`)", inline=True)
                embed.add_field(name="Channel", value=message.channel.mention, inline=True)
                embed.add_field(name="Action Taken", value=f"**{action_summary}**", inline=True)

                # Sanitize / spoiler domains to prevent accidental clicks
                sanitized_domains = ", ".join(
                    f"`||{d.replace('.', '[.]')}||`" for d, _ in flagged_threats[:5]
                )
                if len(flagged_threats) > 5:
                    sanitized_domains += f" (+{len(flagged_threats) - 5} more)"
                embed.add_field(name="Flagged Domain(s)", value=sanitized_domains, inline=True)
                embed.add_field(name="Detection Reason", value=f"`{reason}`", inline=True)

                # Account Creation Age
                account_age = discord.utils.format_dt(author.created_at, style="R")
                embed.add_field(name="Account Created", value=account_age, inline=True)

                # Sanitized message preview (case-insensitive http defang & code-block escape)
                sanitized_content = re.sub(r"http", "hxxp", message.content, flags=re.IGNORECASE)
                sanitized_content = sanitized_content.replace("```", "`\u200b`\u200b`")
                if len(sanitized_content) > 900:
                    sanitized_content = sanitized_content[:900] + "..."
                embed.add_field(
                    name="Original Message Content",
                    value=f"```\n{sanitized_content}\n```",
                    inline=False,
                )
                embed.set_footer(text=f"ScamShield v{self.__version__}")
                try:
                    await log_channel.send(embed=embed)
                except (discord.Forbidden, discord.HTTPException) as err:
                    log.debug(f"Failed to send modlog embed to {log_channel_id}: {err}")

    # -------------------------------------------------------------------------
    # Listeners
    # -------------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        await self._handle_message_scan(message)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        if before.content == after.content:
            return
        if not after.guild:
            return
        await self._handle_message_scan(after, is_edit=True)

    # -------------------------------------------------------------------------
    # User Commands
    # -------------------------------------------------------------------------

    @commands.group(invoke_without_command=True)
    async def scamshield(self, ctx: commands.Context):
        """Commands for checking and viewing ScamShield protection status."""
        await ctx.send_help()

    @scamshield.command(name="check")
    async def scamshield_check(self, ctx: commands.Context, url_or_domain: str):
        """Check if a URL or domain is flagged as a scam/phishing link."""
        domain = self._clean_domain(self._normalize_homoglyphs(url_or_domain))
        if not domain:
            await ctx.send("❌ Invalid URL or domain format provided.")
            return

        whitelist = set()
        blacklist = set()
        if ctx.guild:
            guild_config = await self.config.guild(ctx.guild).all()
            whitelist = set(guild_config["whitelist"])
            blacklist = set(guild_config["custom_blacklist"])

        is_threat, reason = self.check_domain_threat(domain, whitelist, blacklist)

        embed = discord.Embed(
            title=f"ScamShield Lookup: {domain}",
            timestamp=discord.utils.utcnow(),
        )

        if is_threat:
            embed.color = discord.Color.red()
            embed.description = "⚠️ **FLAGGED AS DANGEROUS / PHISHING**"
            embed.add_field(name="Status", value="❌ Malicious", inline=True)
            embed.add_field(name="Detection Reason", value=f"`{reason}`", inline=True)
        else:
            embed.color = discord.Color.green()
            embed.description = "✅ **CLEAN / NO THREAT DETECTED**"
            embed.add_field(name="Status", value="✅ Safe", inline=True)
            embed.add_field(name="Note", value="Domain is not in threat feeds or heuristics.", inline=True)

        await ctx.send(embed=embed)

    @scamshield.command(name="stats")
    async def scamshield_stats(self, ctx: commands.Context):
        """View global threat database size and server blocked statistics."""
        embed = discord.Embed(
            title="🛡️ ScamShield Statistics",
            color=await ctx.embed_color(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(
            name="Threat Feed Database",
            value=f"**{len(self._threat_domains):,}** active threat domains",
            inline=True,
        )

        if self._last_feed_update:
            last_dt = datetime.datetime.fromtimestamp(self._last_feed_update, tz=datetime.timezone.utc)
            embed.add_field(
                name="Last Feed Sync",
                value=discord.utils.format_dt(last_dt, style="R"),
                inline=True,
            )
        else:
            embed.add_field(name="Last Feed Sync", value="Loaded initial seed", inline=True)

        if ctx.guild:
            blocked_count = await self.config.guild(ctx.guild).stats_blocked()
            embed.add_field(
                name="Server Threats Intercepted",
                value=f"**{blocked_count:,}** threats blocked",
                inline=False,
            )

        embed.set_footer(text=f"ScamShield v{self.__version__}")
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # Admin Settings Commands
    # -------------------------------------------------------------------------

    @commands.guild_only()
    @commands.admin_or_permissions(manage_guild=True)
    @commands.group(name="scamset")
    async def scamset(self, ctx: commands.Context):
        """Configure ScamShield anti-phishing protection settings for this server."""
        if ctx.invoked_subcommand is None:
            await self._show_guild_settings(ctx)

    async def _show_guild_settings(self, ctx: commands.Context):
        cfg = await self.config.guild(ctx.guild).all()
        log_channel = ctx.guild.get_channel(cfg["log_channel"]) if cfg["log_channel"] else None

        embed = discord.Embed(
            title=f"🛡️ ScamShield Settings for {ctx.guild.name}",
            color=await ctx.embed_color(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Protection Status", value="✅ Enabled" if cfg["enabled"] else "❌ Disabled", inline=True)
        embed.add_field(name="Action on Threat", value=f"`{cfg['action'].upper()}`", inline=True)
        embed.add_field(name="Timeout Duration", value=f"`{cfg['timeout_minutes']} minutes`", inline=True)
        embed.add_field(name="ModLog Channel", value=log_channel.mention if log_channel else "`None`", inline=True)
        embed.add_field(name="Channel Warning", value="✅ Enabled" if cfg["notify_channel"] else "❌ Disabled", inline=True)
        embed.add_field(name="Scan Edited Messages", value="✅ Enabled" if cfg["scan_edits"] else "❌ Disabled", inline=True)
        embed.add_field(name="Custom Blacklist", value=f"**{len(cfg['custom_blacklist'])}** domains", inline=True)
        embed.add_field(name="Custom Whitelist", value=f"**{len(cfg['whitelist'])}** domains", inline=True)
        embed.add_field(name="Ignored Roles", value=f"**{len(cfg['ignore_roles'])}** roles", inline=True)
        embed.add_field(name="Total Threats Blocked", value=f"**{cfg['stats_blocked']:,}**", inline=False)
        embed.set_footer(text=f"Use `{ctx.clean_prefix}scamset action <action>` to change protection actions.")
        await ctx.send(embed=embed)

    @scamset.command(name="toggle")
    async def scamset_toggle(self, ctx: commands.Context):
        """Enable or disable ScamShield protection in this server."""
        current = await self.config.guild(ctx.guild).enabled()
        await self.config.guild(ctx.guild).enabled.set(not current)
        status = "enabled" if not current else "disabled"
        await ctx.send(f"🛡️ ScamShield protection is now **{status}** for this server.")

    @scamset.command(name="action")
    async def scamset_action(self, ctx: commands.Context, action: str):
        """Set the enforcement action when a scam link is detected.

        Valid options: `delete`, `timeout`, `kick`, `ban`, `log_only`
        """
        action = action.lower().strip()
        valid_actions = ["delete", "timeout", "kick", "ban", "log_only"]
        if action not in valid_actions:
            await ctx.send(f"❌ Invalid action. Choose from: `{', '.join(valid_actions)}`")
            return

        await self.config.guild(ctx.guild).action.set(action)
        await ctx.send(f"✅ Enforcement action set to **`{action.upper()}`**.")

    @scamset.command(name="timeout")
    async def scamset_timeout(self, ctx: commands.Context, minutes: int):
        """Set the timeout duration in minutes when action is set to `timeout`."""
        if minutes < 1 or minutes > 40320:  # Max 28 days
            await ctx.send("❌ Timeout duration must be between 1 minute and 40320 minutes (28 days).")
            return
        await self.config.guild(ctx.guild).timeout_minutes.set(minutes)
        await ctx.send(f"✅ Timeout duration set to **`{minutes} minutes`**.")

    @scamset.command(name="logchannel")
    async def scamset_logchannel(
        self, ctx: commands.Context, channel: Optional[Union[discord.TextChannel, str]] = None
    ):
        """Set or clear the moderation log channel for scam alerts."""
        if isinstance(channel, discord.TextChannel):
            await self.config.guild(ctx.guild).log_channel.set(channel.id)
            await ctx.send(f"✅ ScamShield alerts will be sent to {channel.mention}.")
        elif channel is None or channel.lower() in ("none", "clear", "off"):
            await self.config.guild(ctx.guild).log_channel.set(None)
            await ctx.send("✅ ScamShield alert log channel cleared.")
        else:
            await ctx.send("❌ Invalid text channel. Mention a channel or pass `none` to clear.")

    @scamset.command(name="notify")
    async def scamset_notify(self, ctx: commands.Context, enabled: bool):
        """Toggle whether to send a temporary warning in the chat channel when a scam message is deleted."""
        await self.config.guild(ctx.guild).notify_channel.set(enabled)
        status = "enabled" if enabled else "disabled"
        await ctx.send(f"✅ Public deletion notice in chat is now **{status}**.")

    @scamset.command(name="scanedits")
    async def scamset_scanedits(self, ctx: commands.Context, enabled: bool):
        """Toggle whether to scan edited messages for scam links."""
        await self.config.guild(ctx.guild).scan_edits.set(enabled)
        status = "enabled" if enabled else "disabled"
        await ctx.send(f"✅ Scanning edited messages is now **{status}**.")

    @scamset.group(name="blacklist", invoke_without_command=True)
    async def scamset_blacklist(self, ctx: commands.Context):
        """Manage custom blacklisted domains for this server."""
        await ctx.send_help()

    @scamset_blacklist.command(name="add")
    async def scamset_blacklist_add(self, ctx: commands.Context, domain: str):
        """Add a domain to this server's custom blacklist."""
        cleaned = self._clean_domain(domain)
        if not cleaned:
            await ctx.send("❌ Invalid domain format.")
            return

        async with self.config.guild(ctx.guild).custom_blacklist() as bl:
            if cleaned in bl:
                await ctx.send(f"`{cleaned}` is already in the custom blacklist.")
                return
            bl.append(cleaned)

        await ctx.send(f"✅ Added `{cleaned}` to the custom blacklist.")

    @scamset_blacklist.command(name="remove")
    async def scamset_blacklist_remove(self, ctx: commands.Context, domain: str):
        """Remove a domain from this server's custom blacklist."""
        cleaned = self._clean_domain(domain)
        if not cleaned:
            await ctx.send("❌ Invalid domain format.")
            return

        async with self.config.guild(ctx.guild).custom_blacklist() as bl:
            if cleaned not in bl:
                await ctx.send(f"`{cleaned}` is not in the custom blacklist.")
                return
            bl.remove(cleaned)

        await ctx.send(f"✅ Removed `{cleaned}` from the custom blacklist.")

    @scamset_blacklist.command(name="list")
    async def scamset_blacklist_list(self, ctx: commands.Context):
        """List all custom blacklisted domains for this server."""
        bl = await self.config.guild(ctx.guild).custom_blacklist()
        if not bl:
            await ctx.send("No custom blacklisted domains configured.")
            return
        desc = "\n".join(f"• `{d}`" for d in bl[:50])
        if len(bl) > 50:
            desc += f"\n...and {len(bl) - 50} more."
        embed = discord.Embed(title=f"Custom Blacklist ({len(bl)})", description=desc, color=await ctx.embed_color())
        await ctx.send(embed=embed)

    @scamset.group(name="whitelist", invoke_without_command=True)
    async def scamset_whitelist(self, ctx: commands.Context):
        """Manage custom whitelisted domains for this server."""
        await ctx.send_help()

    @scamset_whitelist.command(name="add")
    async def scamset_whitelist_add(self, ctx: commands.Context, domain: str):
        """Add a domain to this server's whitelist (bypasses all threat checks)."""
        cleaned = self._clean_domain(domain)
        if not cleaned:
            await ctx.send("❌ Invalid domain format.")
            return

        async with self.config.guild(ctx.guild).whitelist() as wl:
            if cleaned in wl:
                await ctx.send(f"`{cleaned}` is already in the whitelist.")
                return
            wl.append(cleaned)

        await ctx.send(f"✅ Added `{cleaned}` to the whitelist.")

    @scamset_whitelist.command(name="remove")
    async def scamset_whitelist_remove(self, ctx: commands.Context, domain: str):
        """Remove a domain from this server's whitelist."""
        cleaned = self._clean_domain(domain)
        if not cleaned:
            await ctx.send("❌ Invalid domain format.")
            return

        async with self.config.guild(ctx.guild).whitelist() as wl:
            if cleaned not in wl:
                await ctx.send(f"`{cleaned}` is not in the whitelist.")
                return
            wl.remove(cleaned)

        await ctx.send(f"✅ Removed `{cleaned}` from the whitelist.")

    @scamset_whitelist.command(name="list")
    async def scamset_whitelist_list(self, ctx: commands.Context):
        """List all whitelisted domains for this server."""
        wl = await self.config.guild(ctx.guild).whitelist()
        if not wl:
            await ctx.send("No custom whitelisted domains configured.")
            return
        desc = "\n".join(f"• `{d}`" for d in wl[:50])
        if len(wl) > 50:
            desc += f"\n...and {len(wl) - 50} more."
        embed = discord.Embed(title=f"Custom Whitelist ({len(wl)})", description=desc, color=await ctx.embed_color())
        await ctx.send(embed=embed)

    @scamset.group(name="ignore", invoke_without_command=True)
    async def scamset_ignore(self, ctx: commands.Context):
        """Manage roles that bypass ScamShield link scanning."""
        await ctx.send_help()

    @scamset_ignore.command(name="add")
    async def scamset_ignore_add(self, ctx: commands.Context, role: discord.Role):
        """Add a role to the bypass list."""
        async with self.config.guild(ctx.guild).ignore_roles() as roles:
            if role.id in roles:
                await ctx.send(f"{role.name} is already ignored.")
                return
            roles.append(role.id)
        await ctx.send(f"✅ Added {role.mention} to the ScamShield bypass list.")

    @scamset_ignore.command(name="remove")
    async def scamset_ignore_remove(self, ctx: commands.Context, role: discord.Role):
        """Remove a role from the bypass list."""
        async with self.config.guild(ctx.guild).ignore_roles() as roles:
            if role.id not in roles:
                await ctx.send(f"{role.name} is not in the bypass list.")
                return
            roles.remove(role.id)
        await ctx.send(f"✅ Removed {role.mention} from the ScamShield bypass list.")

    @scamset_ignore.command(name="list")
    async def scamset_ignore_list(self, ctx: commands.Context):
        """List all roles that bypass ScamShield link scanning."""
        role_ids = await self.config.guild(ctx.guild).ignore_roles()
        if not role_ids:
            await ctx.send("No roles are currently bypassing ScamShield.")
            return
        roles = [ctx.guild.get_role(r_id) for r_id in role_ids if ctx.guild.get_role(r_id)]
        desc = "\n".join(f"• {r.mention}" for r in roles) if roles else "No valid roles found."
        embed = discord.Embed(title="Ignored Bypass Roles", description=desc, color=await ctx.embed_color())
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # Bot Owner Commands
    # -------------------------------------------------------------------------

    @commands.is_owner()
    @commands.group(name="scamshieldadmin", invoke_without_command=True)
    async def scamshieldadmin(self, ctx: commands.Context):
        """Global owner administration commands for ScamShield."""
        await ctx.send_help()

    @scamshieldadmin.command(name="update")
    async def scamshieldadmin_update(self, ctx: commands.Context):
        """Force an immediate download and sync of threat feeds."""
        async with ctx.typing():
            count = await self._sync_threat_feeds()
        await ctx.send(f"✅ Threat feeds successfully updated. Loaded **{count:,}** threat domains in memory.")

    @scamshieldadmin.command(name="interval")
    async def scamshieldadmin_interval(self, ctx: commands.Context, hours: int):
        """Set how often (in hours) threat feeds are synced (1 to 168 hours)."""
        if hours < 1 or hours > 168:
            await ctx.send("❌ Interval must be between 1 and 168 hours.")
            return
        await self.config.update_interval_hours.set(hours)
        self.feed_update_loop.change_interval(hours=hours)
        await ctx.send(f"✅ Threat feed sync interval set to every **{hours} hour(s)**.")

    @scamshieldadmin.group(name="feeds", invoke_without_command=True)
    async def scamshieldadmin_feeds(self, ctx: commands.Context):
        """Manage global threat feed URLs."""
        await ctx.send_help()

    @scamshieldadmin_feeds.command(name="list")
    async def scamshieldadmin_feeds_list(self, ctx: commands.Context):
        """List configured threat feed URLs."""
        feeds = await self.config.feed_urls()
        if not feeds:
            await ctx.send("No threat feed URLs configured.")
            return
        desc = "\n".join(f"• `<{u}>`" for u in feeds)
        embed = discord.Embed(title=f"Configured Threat Feeds ({len(feeds)})", description=desc, color=await ctx.embed_color())
        await ctx.send(embed=embed)

    @scamshieldadmin_feeds.command(name="add")
    async def scamshieldadmin_feeds_add(self, ctx: commands.Context, url: str):
        """Add a threat feed URL."""
        if not url.startswith(("http://", "https://")):
            await ctx.send("❌ Feed URL must start with `http://` or `https://`.")
            return
        async with self.config.feed_urls() as feeds:
            if url in feeds:
                await ctx.send("That feed URL is already configured.")
                return
            feeds.append(url)
        await ctx.send(f"✅ Added feed `<{url}>`. Run `{ctx.clean_prefix}scamshieldadmin update` to sync now.")

    @scamshieldadmin_feeds.command(name="remove")
    async def scamshieldadmin_feeds_remove(self, ctx: commands.Context, url: str):
        """Remove a threat feed URL."""
        async with self.config.feed_urls() as feeds:
            if url not in feeds:
                await ctx.send("That feed URL is not configured.")
                return
            feeds.remove(url)
        await ctx.send(f"✅ Removed feed `<{url}>`.")
