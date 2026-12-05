# 🍅 Tomatoboard

Not every take deserves a star. Some deserve a tomato.

A self-hosted Discord reaction-board bot inspired by Starboard's configurable voting and posting mechanics. Users approve their own lighthearted takes for participation; reactions determine which approved messages reach the board. No rankings of people or automatic reposting of unapproved messages.

## Quick start

1. Create an application at https://discord.com/developers/applications and add a bot.
2. Enable Message Content Intent. Invite with bot and applications.commands scopes; grant View Channel, Read Message History, Send Messages, Embed Links and Add Reactions. No Administrator permission is needed.
3. Copy .env.example to .env and set DISCORD_TOKEN. Keep your token private.
4. Run:

```sh
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python bot.py
```

Or run `docker compose up -d --build`. SQLite lives in a persistent volume. Run exactly one instance per database. Set TEST_GUILD_ID for rapid command sync in a development server. Global commands may take time to appear.

In Discord run `/setup channel:#tomatoboard source:#general required:3`. Members can right-click their own messages → Apps → Submit my take, or use /tomato submit with a message link. The bot seeds reactions, counts unique human voters, and publishes when the threshold is met. Removing reactions can remove a post. Counter-votes are optional.

## Commands

| Command | Purpose |
| --- | --- |
| /setup | Create the main board and allow a source |
| /tomatoboard create | Create a named board |
| /tomatoboard allow / block | Allow or disable a source |
| /tomatoboard list / delete | List or delete boards |
| /settings view | Show effective settings |
| /settings edit main | Posting/removal thresholds, emojis, destination, enabled |
| /settings edit appearance | Embed color and attachments |
| /settings edit filters | Length, attachment requirement and excluded terms |
| /settings edit tiers | Score-based embed colors, e.g. 5:#e74c3c,10:#a93226 |
| /settings edit advanced | Mirror voting, maximum submission age |
| /overrides channel / reset | Channel-specific thresholds and destinations |
| /tomato submit | Author approves their own message |
| /tomato withdraw / optout | Remove one or all of your submissions |
| /tomato moderate | Lock, unlock, freeze, unfreeze or dismiss |
| /tomato random | Random approved posted take |
| /tomato stats | Aggregate board statistics |

Settings changes refresh existing entries. Votes on original and mirror are deduplicated; bots and authors are excluded. Counter-votes take precedence. Thresholds support hysteresis. Source edits revoke approval, and deleting an original or mirror withdraws its entry. The bot only accepts public, non-age-restricted text channels. Moderation commands require Discord permissions.

## Status and limitations

Independent implementation, not a copy of Starboard code or documentation. Supports named boards, channel overrides, configurable voting and appearance, persistence, and basic moderation. Does not yet implement role/emoji override hierarchies, regex and role-based custom filters, interactive setup wizard, or exact Starboard command compatibility. Deliberately excludes negative user rankings and reward roles for shaming people. Live Discord integration needs testing; events missed while offline are not fully replayed. Avoid posting sensitive or personal material even if the author submits it.

Run unit tests with `python -m unittest discover -s tests -v`. GitHub Actions checks syntax, command registration and the scoring engine.
