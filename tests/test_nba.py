import datetime
import importlib.util
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock


def _install_stubs():
    """Install lightweight stubs for discord, aiohttp, and redbot when not installed."""
    if "aiohttp" not in sys.modules:
        aiohttp_mod = types.ModuleType("aiohttp")
        aiohttp_mod.ClientTimeout = lambda **kwargs: kwargs
        aiohttp_mod.ClientSession = MagicMock
        aiohttp_mod.ClientError = Exception
        sys.modules["aiohttp"] = aiohttp_mod

    if "discord" not in sys.modules:
        discord_mod = types.ModuleType("discord")
        discord_mod.Color = MagicMock()
        discord_mod.Embed = MagicMock
        discord_mod.utils = MagicMock()
        discord_mod.Message = object
        discord_mod.Member = object
        discord_mod.TextChannel = object
        discord_mod.Role = object
        discord_mod.Forbidden = Exception
        discord_mod.NotFound = Exception
        discord_mod.HTTPException = Exception
        sys.modules["discord"] = discord_mod

    if "discord.ext" not in sys.modules:
        ext_mod = types.ModuleType("discord.ext")
        tasks_mod = types.ModuleType("discord.ext.tasks")

        def loop(**kwargs):
            def decorator(fn):
                fn.before_loop = lambda f: f
                fn.start = MagicMock()
                fn.cancel = MagicMock()
                fn.change_interval = MagicMock()
                return fn

            return decorator

        tasks_mod.loop = loop
        ext_mod.tasks = tasks_mod
        sys.modules["discord"].ext = ext_mod
        sys.modules["discord.ext"] = ext_mod
        sys.modules["discord.ext.tasks"] = tasks_mod

    if "redbot" not in sys.modules:
        redbot_mod = types.ModuleType("redbot")
        core_mod = types.ModuleType("redbot.core")
        bot_mod = types.ModuleType("redbot.core.bot")

        class _Cog:
            @classmethod
            def listener(cls):
                return lambda fn: fn

        def _identity_cmd(*args, **kwargs):
            def decorator(fn):
                fn.command = lambda *a, **kw: _identity_cmd(*a, **kw)
                fn.group = lambda *a, **kw: _identity_cmd(*a, **kw)
                return fn

            return decorator

        commands_mod = types.ModuleType("redbot.core.commands")
        commands_mod.Cog = _Cog
        commands_mod.Context = object
        commands_mod.command = _identity_cmd
        commands_mod.group = _identity_cmd
        commands_mod.guild_only = lambda: (lambda fn: fn)
        commands_mod.admin_or_permissions = lambda **kw: (lambda fn: fn)
        commands_mod.is_owner = lambda: (lambda fn: fn)

        core_mod.commands = commands_mod
        core_mod.Config = MagicMock()
        bot_mod.Red = object
        redbot_mod.core = core_mod

        sys.modules["redbot"] = redbot_mod
        sys.modules["redbot.core"] = core_mod
        sys.modules["redbot.core.commands"] = commands_mod
        sys.modules["redbot.core.bot"] = bot_mod


_install_stubs()

NBA_PATH = Path(__file__).resolve().parents[1] / "nba" / "nba.py"
spec = importlib.util.spec_from_file_location("nba_under_test", NBA_PATH)
nba_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nba_mod)

NBA = nba_mod.NBA

SAMPLE_TEAMS = [
    {"id": "13", "abbreviation": "LAL", "name": "Lakers", "displayName": "Los Angeles Lakers", "shortDisplayName": "Lakers", "location": "Los Angeles", "slug": "los-angeles-lakers"},
    {"id": "6", "abbreviation": "DAL", "name": "Mavericks", "displayName": "Dallas Mavericks", "shortDisplayName": "Mavericks", "location": "Dallas", "slug": "dallas-mavericks"},
    {"id": "9", "abbreviation": "GS", "name": "Warriors", "displayName": "Golden State Warriors", "shortDisplayName": "Warriors", "location": "Golden State", "slug": "golden-state-warriors"},
    {"id": "2", "abbreviation": "BOS", "name": "Celtics", "displayName": "Boston Celtics", "shortDisplayName": "Celtics", "location": "Boston", "slug": "boston-celtics"},
]


def test_resolve_team_variants():
    assert NBA.resolve_team("LAL", SAMPLE_TEAMS)["id"] == "13"
    assert NBA.resolve_team("lakers", SAMPLE_TEAMS)["id"] == "13"
    assert NBA.resolve_team("mavs", SAMPLE_TEAMS)["id"] == "6"
    assert NBA.resolve_team("dubs", SAMPLE_TEAMS)["id"] == "9"
    assert NBA.resolve_team("golden state", SAMPLE_TEAMS)["id"] == "9"
    assert NBA.resolve_team("Boston", SAMPLE_TEAMS)["id"] == "2"
    assert NBA.resolve_team("unknown-team", SAMPLE_TEAMS) is None


def test_find_next_game_skips_post_and_picks_earliest_pre():
    now = datetime.datetime(2026, 11, 28, 15, 0, tzinfo=datetime.timezone.utc)
    schedule = {
        "events": [
            {
                "id": "1",
                "date": "2026-11-27T03:00Z",
                "competitions": [{"status": {"type": {"state": "post"}}}],
            },
            {
                "id": "3",
                "date": "2026-12-01T02:00Z",
                "competitions": [{"status": {"type": {"state": "pre"}}}],
            },
            {
                "id": "2",
                "date": "2026-11-29T01:30Z",
                "competitions": [{"status": {"type": {"state": "pre"}}}],
            },
        ]
    }
    event, dt = NBA.find_next_game(schedule, now=now)
    assert event["id"] == "2"
    assert dt == datetime.datetime(2026, 11, 29, 1, 30, tzinfo=datetime.timezone.utc)


def test_find_next_game_prefers_live_game():
    now = datetime.datetime(2026, 11, 28, 15, 0, tzinfo=datetime.timezone.utc)
    schedule = {
        "events": [
            {
                "id": "10",
                "date": "2026-11-29T01:30Z",
                "competitions": [{"status": {"type": {"state": "pre"}}}],
            },
            {
                "id": "9",
                "date": "2026-11-28T14:00Z",
                "competitions": [{"status": {"type": {"state": "in"}}}],
            },
        ]
    }
    event, _ = NBA.find_next_game(schedule, now=now)
    assert event["id"] == "9"


def test_format_local_time_contains_discord_timestamps():
    dt = datetime.datetime(2026, 11, 29, 1, 30, tzinfo=datetime.timezone.utc)
    unix_ts = int(dt.timestamp())
    formatted = NBA.format_local_time(dt, tz_name="UTC")
    assert f"<t:{unix_ts}:F>" in formatted
    assert f"<t:{unix_ts}:R>" in formatted
    assert "UTC" in formatted


def test_compute_schedule_expiry():
    cog = NBA.__new__(NBA)
    now_dt = datetime.datetime(2026, 11, 28, 15, 0, tzinfo=datetime.timezone.utc)
    now_ts = now_dt.timestamp()

    # Game 2 days away -> full 6h TTL
    far_sched = {
        "events": [
            {"id": "1", "date": "2026-11-30T20:00Z", "competitions": [{"status": {"type": {"state": "pre"}}}]}
        ]
    }
    assert cog._compute_schedule_expiry(far_sched, now_ts) == now_ts + nba_mod.SCHEDULE_CACHE_TTL

    # Live game -> 60s TTL
    live_sched = {
        "events": [
            {"id": "2", "date": "2026-11-28T14:30Z", "competitions": [{"status": {"type": {"state": "in"}}}]}
        ]
    }
    assert cog._compute_schedule_expiry(live_sched, now_ts) == now_ts + nba_mod.LIVE_SCHEDULE_CACHE_TTL


def test_espn_blocked_uses_static_teams_and_thesportsdb():
    import asyncio
    from unittest.mock import AsyncMock

    cog = NBA.__new__(NBA)
    cog._teams_cache = None
    cog._schedule_cache = {}
    cog._espn_blocked = True
    cog._fetch_json = AsyncMock(side_effect=AssertionError("ESPN should not be called when _espn_blocked is True"))
    cog._get_thesportsdb_schedule = AsyncMock(
        return_value={
            "events": [
                {"id": "99", "date": "2026-12-11T03:00Z", "competitions": [{"status": {"type": {"state": "pre"}}}]}
            ]
        }
    )

    teams = asyncio.run(cog._get_teams())
    assert len(teams) == 30

    sched = asyncio.run(cog._get_team_schedule("13", team_display_name="Los Angeles Lakers"))
    assert sched["events"][0]["id"] == "99"
    cog._get_thesportsdb_schedule.assert_awaited_once_with("Los Angeles Lakers")
