# ScamShield Cog

A real-time anti-phishing, scam link protection, and malicious URL shield cog for [Red-DiscordBot](https://github.com/Cog-Creators/Red-DiscordBot).

ScamShield automatically inspects incoming and edited messages across your server to intercept and eliminate fake Discord Nitro gifts, Steam account hijackers, and crypto drainer phishing links before users click them.

---

## Features

- **Multi-Layer Threat Engine:**
  - **Community Phishing Feeds:** Synchronizes with open-source threat databases in the background, caching tens of thousands of active scam domains in memory for instant $O(1)$ lookup times.
  - **Deceptive Brand Typosquatting Heuristics:** Catches unlisted zero-day lookalike domains targeting Discord, Steam, Nitro, Telegram, and popular crypto wallets on suspicious TLDs (e.g. `dlscord.gift`, `discord-nitro.xyz`, `steamcommunnity.com`).
  - **Homoglyph & Punycode Normalization:** Unmasks Cyrillic/Unicode character spoofing (e.g. `dіscord.com`).
- **Flexible Automated Enforcement:**
  - Configurable server action: `delete` (default), `timeout`, `kick`, `ban`, or `log_only`.
  - Configurable timeout duration (1 minute to 28 days).
- **Sanitized ModLog Embeds:**
  - Posts rich incident reports to your configured staff channel with user info, account age, flagged domain (spoilered & defanged `[.]`), detection reason, and sanitized message preview (`hxxp`).
- **Custom Whitelists & Blacklists:**
  - Guild-level domain overrides and bypass roles.
- **Zero External C Dependencies:**
  - Pure Python built on standard `discord.py` and `aiohttp`.

---

## Installation

Add the repository (if not added yet):
```ini
[p]repo add gnet-cogs https://github.com/zigagrcar/gnet-cogs
```

Install the cog:
```ini
[p]cog install gnet-cogs scamshield
```

Load the cog:
```ini
[p]load scamshield
```

---

## Commands

### User Commands

| Command | Description | Example |
| :--- | :--- | :--- |
| `[p]scamshield check <url_or_domain>` | Inspect any URL or domain against the threat engine. | `[p]scamshield check dlscord.gift`<br>`[p]scamshield check discord.gg/abc` |
| `[p]scamshield stats` | View active threat database size and total blocked server threats. | `[p]scamshield stats` |

### Server Admin Commands (`[p]scamset`)

*Requires `Manage Server` or Bot Admin permissions.*

| Command | Description | Example |
| :--- | :--- | :--- |
| `[p]scamset` | View current ScamShield server settings. | `[p]scamset` |
| `[p]scamset toggle` | Enable or disable ScamShield in the server. | `[p]scamset toggle` |
| `[p]scamset action <action>` | Set enforcement action (`delete`, `timeout`, `kick`, `ban`, `log_only`). | `[p]scamset action timeout` |
| `[p]scamset timeout <minutes>` | Set duration for timeouts (default 60 mins). | `[p]scamset timeout 120` |
| `[p]scamset logchannel [#channel\|none]` | Set or clear the moderation alert log channel. | `[p]scamset logchannel #mod-logs` |
| `[p]scamset notify <true\|false>` | Toggle public deletion notice in chat channel. | `[p]scamset notify false` |
| `[p]scamset scanedits <true\|false>` | Toggle scanning of edited messages. | `[p]scamset scanedits true` |
| `[p]scamset blacklist <add\|remove\|list> [domain]` | Manage custom server blacklist. | `[p]scamset blacklist add badlink.xyz` |
| `[p]scamset whitelist <add\|remove\|list> [domain]` | Manage custom server whitelist (bypasses checks). | `[p]scamset whitelist add mydomain.com` |
| `[p]scamset ignore <add\|remove\|list> [role]` | Add or remove roles that bypass scanning. | `[p]scamset ignore add @Moderators` |

### Bot Owner Commands (`[p]scamshieldadmin`)

| Command | Description |
| :--- | :--- |
| `[p]scamshieldadmin update` | Force an immediate sync and download of all threat feeds. |
| `[p]scamshieldadmin interval <hours>` | Set threat feed sync interval (1 to 168 hours). |
| `[p]scamshieldadmin feeds <list\|add\|remove> [url]` | View, add, or remove global threat feed URLs. |

---

## Requirements

- Red-DiscordBot >= 3.5.0
- Python >= 3.9
