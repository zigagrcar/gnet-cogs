import asyncio
import datetime
import logging
import time
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp
import discord
from redbot.core import Config, commands
from redbot.core.bot import Red

log = logging.getLogger("red.gnet-cogs.nba")

ESPN_NBA_BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=10, connect=4, sock_read=6)
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36"
)

TEAMS_CACHE_TTL = 86400  # 24 hours
SCHEDULE_CACHE_TTL = 21600  # 6 hours (at most one game per day)
LIVE_SCHEDULE_CACHE_TTL = 60  # 1 minute while a game is live or tip-off has passed

# Common fan/colloquial aliases mapped to ESPN team abbreviations (lowercase)
TEAM_ALIASES: Dict[str, str] = {
    "mavs": "dal",
    "sixers": "phi",
    "76ers": "phi",
    "dubs": "gs",
    "gsw": "gs",
    "golden state": "gs",
    "warriors": "gs",
    "wolves": "min",
    "twolves": "min",
    "timberwolves": "min",
    "pels": "no",
    "nop": "no",
    "pelicans": "no",
    "blazers": "por",
    "trail blazers": "por",
    "cavs": "cle",
    "clips": "lac",
    "clippers": "lac",
    "lak": "lal",
    "lakers": "lal",
    "nyk": "ny",
    "knicks": "ny",
    "nets": "bkn",
    "bkn": "bkn",
    "sas": "sa",
    "spurs": "sa",
    "phx": "phx",
    "suns": "phx",
    "uta": "utah",
    "jazz": "utah",
    "was": "wsh",
    "wizards": "wsh",
}


class NBAAPIError(Exception):
    """Base exception for ESPN NBA API errors."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class RateLimitError(NBAAPIError):
    """Raised when the API throttles requests (HTTP 429)."""

    def __init__(self):
        super().__init__("ESPN API is currently rate-limiting requests. Please try again in a moment.")


class APIDownError(NBAAPIError):
    """Raised when the API is unreachable or returns server errors."""

    def __init__(self, reason: str = "service unavailable"):
        super().__init__(f"ESPN NBA API is currently unreachable ({reason}). Please try again later.")


class NBA(commands.Cog):
    """Look up the next upcoming (or live) NBA game for any team in local time."""

    __author__ = "zigagrcar"
    __version__ = "1.0.0"
    __red_end_user_data_statement__ = (
        "This cog stores optional server timezone configuration. "
        "It does not persistently store data about individual end users."
    )

    def __init__(self, bot: Red):
        self.bot = bot
        self.session = aiohttp.ClientSession(headers={"User-Agent": USER_AGENT})

        self.config = Config.get_conf(self, identifier=8675309003, force_registration=True)
        self.config.register_guild(timezone=None)

        # In-memory caches:
        # _teams_cache: (teams_list, fetched_at)
        # _schedule_cache: {team_id: (schedule_data, expires_at)}
        self._teams_cache: Optional[Tuple[List[Dict[str, Any]], float]] = None
        self._schedule_cache: Dict[str, Tuple[Dict[str, Any], float]] = {}

    async def cog_unload(self):
        await self.session.close()

    async def red_delete_data_for_user(self, *, requester: str, user_id: int) -> None:
        """Nothing to delete — this cog does not store personal user data."""
        return

    # -------------------------------------------------------------------------
    # ESPN API Helpers
    # -------------------------------------------------------------------------

    async def _fetch_json(self, url: str, retries: int = 2) -> Dict[str, Any]:
        """Perform an async GET request with transient 5xx retries and logging."""
        last_err: Optional[NBAAPIError] = None
        for attempt in range(retries + 1):
            try:
                async with self.session.get(url, timeout=REQUEST_TIMEOUT) as resp:
                    if resp.status == 429:
                        log.warning("ESPN NBA API rate limited (HTTP 429) for %s", url)
                        raise RateLimitError()
                    if resp.status >= 500:
                        body = (await resp.text())[:200]
                        log.warning(
                            "ESPN NBA API returned HTTP %s for %s (attempt %d/%d): %s",
                            resp.status,
                            url,
                            attempt + 1,
                            retries + 1,
                            body,
                        )
                        last_err = APIDownError(f"HTTP {resp.status}")
                        if attempt < retries:
                            await asyncio.sleep(0.75 * (attempt + 1))
                            continue
                        raise last_err
                    if resp.status != 200:
                        log.warning("ESPN NBA API returned HTTP %s for %s", resp.status, url)
                        raise NBAAPIError(f"Unexpected API response (HTTP {resp.status}).")
                    return await resp.json(content_type=None)
            except asyncio.TimeoutError:
                log.warning("ESPN NBA API request timed out for %s (attempt %d/%d)", url, attempt + 1, retries + 1)
                last_err = APIDownError("request timed out")
                if attempt < retries:
                    await asyncio.sleep(0.75 * (attempt + 1))
                    continue
                raise last_err
            except aiohttp.ClientError as err:
                log.warning("ESPN NBA API client error for %s: %s", url, err)
                last_err = APIDownError(str(err))
                if attempt < retries:
                    await asyncio.sleep(0.75 * (attempt + 1))
                    continue
                raise last_err
        raise last_err or APIDownError("unknown error")

    async def _get_teams(self) -> List[Dict[str, Any]]:
        """Fetch and cache the list of all 30 NBA teams."""
        now = time.time()
        if self._teams_cache and (now - self._teams_cache[1]) < TEAMS_CACHE_TTL:
            return self._teams_cache[0]

        try:
            data = await self._fetch_json(f"{ESPN_NBA_BASE}/teams")
        except NBAAPIError:
            if self._teams_cache:
                log.warning("Returning stale cached NBA teams list after API failure.")
                return self._teams_cache[0]
            raise
        teams: List[Dict[str, Any]] = []
        for sport in data.get("sports", []):
            for league in sport.get("leagues", []):
                for entry in league.get("teams", []):
                    team = entry.get("team")
                    if team:
                        teams.append(team)

        if teams:
            self._teams_cache = (teams, now)
        return teams

    def _compute_schedule_expiry(self, data: Dict[str, Any], now: float) -> float:
        """Compute cache expiration timestamp: 6h normally, 60s if live or past tip-off."""
        next_game = self.find_next_game(data, now=datetime.datetime.fromtimestamp(now, tz=datetime.timezone.utc))
        if not next_game:
            return now + SCHEDULE_CACHE_TTL

        event, game_dt = next_game
        state = event["competitions"][0].get("status", {}).get("type", {}).get("state", "").lower()
        if state == "in":
            return now + LIVE_SCHEDULE_CACHE_TTL

        # Don't cache past the scheduled tip-off (+5m buffer) so live status updates promptly
        tipoff_ts = game_dt.timestamp()
        if tipoff_ts <= now:
            return now + LIVE_SCHEDULE_CACHE_TTL
        return min(now + SCHEDULE_CACHE_TTL, tipoff_ts + 300)

    async def _get_team_schedule(self, team_id: str) -> Dict[str, Any]:
        """Fetch and cache a team's next event/schedule from ESPN (lightweight endpoint first)."""
        now = time.time()
        cached = self._schedule_cache.get(team_id)
        if cached and now < cached[1]:
            return cached[0]

        data: Optional[Dict[str, Any]] = None
        try:
            # Lightweight ~20 KB team endpoint includes team.nextEvent
            team_data = await self._fetch_json(f"{ESPN_NBA_BASE}/teams/{team_id}")
            next_events = team_data.get("team", {}).get("nextEvent") or []
            if next_events:
                data = {"events": next_events}
        except NBAAPIError as err:
            log.warning("Lightweight team endpoint failed for team %s (%s); trying full schedule.", team_id, err.message)

        if data is None:
            try:
                data = await self._fetch_json(f"{ESPN_NBA_BASE}/teams/{team_id}/schedule")
            except NBAAPIError:
                if cached:
                    log.warning("Returning stale cached schedule for team %s after API failure.", team_id)
                    return cached[0]
                raise

        expires_at = self._compute_schedule_expiry(data, now)
        self._schedule_cache[team_id] = (data, expires_at)
        return data

    # -------------------------------------------------------------------------
    # Team Resolution & Schedule Parsing
    # -------------------------------------------------------------------------

    @staticmethod
    def resolve_team(query: str, teams: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Resolve a user query (abbreviation, nickname, city, or alias) to an ESPN team dict."""
        q = " ".join(query.strip().lower().split())
        if not q:
            return None

        # Normalize known fan aliases first
        q = TEAM_ALIASES.get(q, q)

        # 1. Exact abbreviation match (e.g. "lal", "bos", "gs")
        for team in teams:
            if team.get("abbreviation", "").lower() == q:
                return team

        # 2. Exact match on nickname, displayName, shortDisplayName, or location
        for team in teams:
            candidates = (
                team.get("name", "").lower(),
                team.get("displayName", "").lower(),
                team.get("shortDisplayName", "").lower(),
                team.get("location", "").lower(),
                team.get("slug", "").lower(),
            )
            if q in candidates:
                return team

        # 3. Substring match on displayName (e.g. "golden", "san antonio", "portland")
        for team in teams:
            if q in team.get("displayName", "").lower():
                return team

        return None

    @staticmethod
    def _parse_iso_utc(date_str: str) -> Optional[datetime.datetime]:
        """Parse an ISO-8601 timestamp (including trailing 'Z') into a UTC datetime."""
        if not date_str:
            return None
        try:
            normalized = date_str.replace("Z", "+00:00")
            dt = datetime.datetime.fromisoformat(normalized)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return dt.astimezone(datetime.timezone.utc)
        except ValueError:
            return None

    @classmethod
    def find_next_game(
        cls,
        schedule_data: Dict[str, Any],
        now: Optional[datetime.datetime] = None,
    ) -> Optional[Tuple[Dict[str, Any], datetime.datetime]]:
        """Select the live game (if any) or the earliest upcoming scheduled game."""
        if now is None:
            now = datetime.datetime.now(datetime.timezone.utc)

        events = schedule_data.get("events", [])
        live_candidate: Optional[Tuple[Dict[str, Any], datetime.datetime]] = None
        upcoming: List[Tuple[datetime.datetime, Dict[str, Any]]] = []

        for event in events:
            competitions = event.get("competitions") or []
            if not competitions:
                continue
            comp = competitions[0]
            status_type = comp.get("status", {}).get("type", {})
            state = status_type.get("state", "").lower()

            event_dt = cls._parse_iso_utc(event.get("date", ""))
            if not event_dt:
                continue

            if state == "in":
                live_candidate = (event, event_dt)
                break
            if state == "pre" and event_dt >= (now - datetime.timedelta(minutes=15)):
                upcoming.append((event_dt, event))

        if live_candidate:
            return live_candidate

        if not upcoming:
            return None

        upcoming.sort(key=lambda item: item[0])
        next_dt, next_event = upcoming[0]
        return next_event, next_dt

    @staticmethod
    def format_local_time(
        dt_utc: datetime.datetime,
        tz_name: Optional[str] = None,
    ) -> str:
        """Format a UTC datetime using Discord dynamic timestamps and optional fixed timezone."""
        unix_ts = int(dt_utc.timestamp())
        lines = [f"<t:{unix_ts}:F> (<t:{unix_ts}:R>)"]

        if tz_name:
            try:
                local_dt = dt_utc.astimezone(ZoneInfo(tz_name))
                lines.append(f"`{local_dt.strftime('%a, %b %d %Y • %H:%M %Z')}`")
            except (ZoneInfoNotFoundError, KeyError):
                pass
        else:
            # Show bot host's local time as a helpful secondary reference
            host_local = dt_utc.astimezone()
            lines.append(f"Bot local: `{host_local.strftime('%a, %b %d • %H:%M %Z')}`")

        return "\n".join(lines)

    # -------------------------------------------------------------------------
    # Commands
    # -------------------------------------------------------------------------

    @commands.command(name="nba")
    async def nba_next_game(self, ctx: commands.Context, *, team: str):
        """Show the next upcoming (or live) NBA game for a team in local time.

        Examples:
        `[p]nba lakers`
        `[p]nba BOS`
        `[p]nba mavs`
        """
        async with ctx.typing():
            try:
                teams = await self._get_teams()
            except NBAAPIError as err:
                await ctx.send(f"❌ {err.message}")
                return

            matched_team = self.resolve_team(team, teams)
            if not matched_team:
                await ctx.send(
                    f"❌ Could not find an NBA team matching `{team}`. "
                    f"Use `{ctx.clean_prefix}nbateams` to see all valid teams."
                )
                return

            team_id = str(matched_team["id"])
            try:
                schedule = await self._get_team_schedule(team_id)
            except NBAAPIError as err:
                await ctx.send(f"❌ {err.message}")
                return

        result = self.find_next_game(schedule)
        if not result:
            await ctx.send(
                f"ℹ️ No upcoming scheduled games found for **{matched_team.get('displayName', team)}**."
            )
            return

        event, game_dt = result
        comp = event["competitions"][0]
        competitors = comp.get("competitors", [])

        home_team = next((c for c in competitors if c.get("homeAway") == "home"), None)
        away_team = next((c for c in competitors if c.get("homeAway") == "away"), None)

        away_name = away_team["team"]["displayName"] if away_team else "TBD"
        home_name = home_team["team"]["displayName"] if home_team else "TBD"

        status_type = comp.get("status", {}).get("type", {})
        state = status_type.get("state", "").lower()
        status_detail = status_type.get("shortDetail") or status_type.get("description") or "Scheduled"

        # Accent color from matched team's hex color
        color_hex = matched_team.get("color")
        try:
            embed_color = discord.Color(int(color_hex, 16)) if color_hex else await ctx.embed_color()
        except ValueError:
            embed_color = await ctx.embed_color()

        title_prefix = "🔴 LIVE" if state == "in" else "🏀 Next NBA Game"
        embed = discord.Embed(
            title=f"{title_prefix}: {away_name} @ {home_name}",
            color=embed_color,
            timestamp=discord.utils.utcnow(),
        )

        # Team logo thumbnail
        logos = matched_team.get("logos") or []
        if logos and logos[0].get("href"):
            embed.set_thumbnail(url=logos[0]["href"])

        tz_name = await self.config.guild(ctx.guild).timezone() if ctx.guild else None
        embed.add_field(
            name="Tip-Off (Your Local Time)",
            value=self.format_local_time(game_dt, tz_name=tz_name),
            inline=False,
        )

        if state == "in" and away_team and home_team:
            away_score = away_team.get("score", {}).get("displayValue", "0")
            home_score = home_team.get("score", {}).get("displayValue", "0")
            embed.add_field(
                name="Live Score",
                value=f"**{away_team['team'].get('abbreviation', 'AWY')}** `{away_score}` — `{home_score}` **{home_team['team'].get('abbreviation', 'HME')}** ({status_detail})",
                inline=False,
            )
        else:
            embed.add_field(name="Status", value=status_detail, inline=True)

        venue = comp.get("venue", {})
        if venue.get("fullName"):
            city = venue.get("address", {}).get("city", "")
            venue_str = f"{venue['fullName']} ({city})" if city else venue["fullName"]
            embed.add_field(name="Venue", value=venue_str, inline=True)

        broadcasts = comp.get("broadcasts") or []
        networks = []
        for b in broadcasts:
            media = b.get("media", {})
            if media.get("shortName"):
                networks.append(media["shortName"])
        if networks:
            embed.add_field(name="Broadcast", value=", ".join(networks[:3]), inline=True)

        embed.set_footer(text=f"Data via ESPN • {matched_team.get('displayName', '')}")
        await ctx.send(embed=embed)

    @commands.command(name="nbateams")
    async def nba_teams(self, ctx: commands.Context):
        """List all 30 NBA teams and their abbreviations."""
        async with ctx.typing():
            try:
                teams = await self._get_teams()
            except NBAAPIError as err:
                await ctx.send(f"❌ {err.message}")
                return

        sorted_teams = sorted(teams, key=lambda t: t.get("displayName", ""))
        lines = [f"`{t.get('abbreviation', '?'):<4}` {t.get('displayName', 'Unknown')}" for t in sorted_teams]

        mid = (len(lines) + 1) // 2
        embed = discord.Embed(
            title="🏀 NBA Teams",
            description=f"Use `{ctx.clean_prefix}nba <team>` with any abbreviation or team name.",
            color=await ctx.embed_color(),
        )
        embed.add_field(name="Teams (A–M)", value="\n".join(lines[:mid]), inline=True)
        embed.add_field(name="Teams (N–Z)", value="\n".join(lines[mid:]), inline=True)
        await ctx.send(embed=embed)

    @commands.guild_only()
    @commands.admin_or_permissions(manage_guild=True)
    @commands.group(name="nbaset", invoke_without_command=True)
    async def nbaset(self, ctx: commands.Context):
        """Configure NBA cog settings for this server."""
        tz = await self.config.guild(ctx.guild).timezone()
        await ctx.send(
            f"🏀 **NBA Settings for {ctx.guild.name}**\n"
            f"• Server Timezone: `{tz or 'Bot local / Discord viewer local'}`\n"
            f"Use `{ctx.clean_prefix}nbaset timezone <IANA_tz|clear>` to change."
        )

    @nbaset.command(name="timezone")
    async def nbaset_timezone(self, ctx: commands.Context, tz_name: str):
        """Set or clear a fixed IANA timezone (e.g. `Europe/Ljubljana`, `America/New_York`, or `clear`)."""
        if tz_name.lower() in ("clear", "none", "reset", "off"):
            await self.config.guild(ctx.guild).timezone.set(None)
            await ctx.send("✅ Server NBA timezone cleared (using Discord dynamic local timestamps + bot local).")
            return

        try:
            ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, KeyError):
            await ctx.send(
                f"❌ Unknown timezone `{tz_name}`. Use an IANA timezone name like "
                "`Europe/Ljubljana`, `America/New_York`, or `UTC`."
            )
            return

        await self.config.guild(ctx.guild).timezone.set(tz_name)
        await ctx.send(f"✅ Server NBA timezone set to `{tz_name}`.")
