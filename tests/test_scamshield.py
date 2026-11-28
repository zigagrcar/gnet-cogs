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
        sys.modules["aiohttp"] = aiohttp_mod

    if "discord" not in sys.modules:
        discord_mod = types.ModuleType("discord")
        discord_mod.Message = object
        discord_mod.Member = object
        discord_mod.TextChannel = object
        discord_mod.Role = object
        discord_mod.Embed = MagicMock
        discord_mod.Color = MagicMock()
        discord_mod.Forbidden = Exception
        discord_mod.NotFound = Exception
        discord_mod.HTTPException = Exception
        discord_mod.utils = MagicMock()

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
        discord_mod.ext = ext_mod
        sys.modules["discord"] = discord_mod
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

SCAMSHIELD_PATH = Path(__file__).resolve().parents[1] / "scamshield" / "scamshield.py"
spec = importlib.util.spec_from_file_location("scamshield_under_test", SCAMSHIELD_PATH)
scamshield_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scamshield_mod)

ScamShield = scamshield_mod.ScamShield


def _make_cog():
    cog = ScamShield.__new__(ScamShield)
    cog._threat_domains = set(scamshield_mod.SEED_THREAT_DOMAINS)
    cog._threat_domains.add("evil.github.io")
    cog._threat_domains.add("phish-example.com")
    return cog


def test_clean_domain_basic_and_paths():
    cog = _make_cog()
    assert cog._clean_domain("https://discord.gg/abc") == "discord.gg"
    assert cog._clean_domain("discord.gg/abc") == "discord.gg"
    assert cog._clean_domain("https://evil.com,") == "evil.com"
    assert cog._clean_domain("https://discord.com@phish-example.com/login") == "phish-example.com"


def test_clean_domain_adblock_rules():
    cog = _make_cog()
    assert cog._clean_domain("||phish.xyz^$all") == "phish.xyz"
    assert cog._clean_domain("@@||discord.com^") is None
    assert cog._clean_domain("||*.example.com^") is None
    assert cog._clean_domain("||example.com/ads.js") is None
    assert cog._clean_domain("0.0.0.0 bad-site.net") == "bad-site.net"


def test_homoglyph_punycode_and_zero_width():
    cog = _make_cog()
    # Cyrillic 'і' in dіscord.com -> Punycode xn--dscord-d2a.com
    # Verify homoglyph + combining marks + zero-width chars are normalized
    assert cog._normalize_homoglyphs("d\u200bі\u0301scord.com") == "discord.com"
    # Punycode for Cyrillic "dіscord.com" -> xn--dscord-11a.com? Test general IDNA decode + homoglyph
    puny = "dіscord.com".encode("idna").decode("ascii")
    assert cog._clean_domain(f"https://{puny}") == "discord.com"


def test_brand_patterns_no_false_positives_on_legit_discord_sites():
    cog = _make_cog()
    for legit in ("discordjs.guide", "discord.js.org", "discord.me", "my-discord-server.org"):
        is_threat, _ = cog.check_domain_threat(legit, set(), set())
        assert not is_threat, f"Unexpectedly flagged {legit}"


def test_brand_patterns_catch_typosquats():
    cog = _make_cog()
    for bad in ("dlscord.gift", "discorcl.com", "disc0rd-app.xyz", "discord-nitro.xyz", "steamcommunnity.com"):
        is_threat, _ = cog.check_domain_threat(bad, set(), set())
        assert is_threat, f"Failed to flag {bad}"


def test_parent_domain_nested_subdomains():
    cog = _make_cog()
    is_threat, reason = cog.check_domain_threat("login.sub.evil.github.io", set(), set())
    assert is_threat
    assert "Parent Domain" in reason


def test_extract_domains_with_expanded_tlds_and_zero_width():
    cog = _make_cog()
    domains = cog._extract_domains_from_text("check out phish\u200b-example.io and disc0rd.gg!")
    assert "phish-example.io" in domains
    assert "disc0rd.gg" in domains
