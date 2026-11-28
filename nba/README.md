# NBA Cog

A lightweight [Red-DiscordBot](https://github.com/Cog-Creators/Red-DiscordBot) cog that looks up the next upcoming (or live) NBA game for any team using ESPN's free public API and renders tip-off in local time.

---

## Features

- **Free & No API Key Required:** Uses ESPN's public NBA API (`site.api.espn.com`), which works from both residential and cloud/VPS hosts.
- **Smart Team Matching:** Supports abbreviations (`LAL`, `BOS`, `GSW`), city/team names (`Golden State`, `Lakers`), and common fan aliases (`mavs`, `sixers`, `dubs`, `wolves`, `pels`, `blazers`, `cavs`).
- **Automatic Local Time:** Uses Discord dynamic timestamps (`<t:UNIX:F>` / `<t:UNIX:R>`) so every user sees tip-off in their own local timezone, plus an optional server IANA timezone (`[p]nbaset timezone`).
- **In-Memory Caching:** Caches the team directory (24h) and team schedules (up to 6h, automatically shortening to 1m near/during live games).

---

## Installation

```ini
[p]repo add gnet-cogs https://github.com/zigagrcar/gnet-cogs
[p]cog install gnet-cogs nba
[p]load nba
```

---

## Commands

| Command | Description | Example |
| :--- | :--- | :--- |
| `[p]nba <team>` | Show the next upcoming (or live) game for a team. | `[p]nba lakers`<br>`[p]nba bos`<br>`[p]nba mavs` |
| `[p]nbateams` | List all 30 NBA teams and their abbreviations. | `[p]nbateams` |
| `[p]nbaset timezone <tz\|clear>` | Set a fixed IANA timezone for this server. | `[p]nbaset timezone Europe/Ljubljana` |

---

## Requirements

- Red-DiscordBot >= 3.5.0
- Python >= 3.9
