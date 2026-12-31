# Schrodinger's Cat

A Discord bot that posts an AI-summarised biology research article daily and weekly, chosen from the Nature Portfolio of journals. Article data comes from the free [Crossref API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/), because Nature's own RSS feeds sit behind a browser check that blocks bots.

Built with [discord.py](https://github.com/Rapptz/discord.py). Lightweight enough to run on a Raspberry Pi or an old Android phone.

## Features

- Automatic **daily** and **weekly** picks, posted to any channel that subscribes
- A short, plain-language AI summary of each article's abstract, with an image when available
- Works with any OpenAI-compatible API (the example setup uses Groq), with an optional fallback model
- Covers *Nature* and ten sister journals (microbiology, cell biology, genetics, immunology, methods, neuroscience, structural biology, ecology & evolution, chemical biology, biotechnology)
- Skips corrections and retraction notices, and tries not to repeat articles
- Local JSON storage, with no database to set up
- Configurable through environment variables

## Commands

| Command | Description | Permission |
|---|---|---|
| `/subscribe` | Send the daily and weekly picks to this channel | Manage Channels |
| `/unsubscribe` | Stop digests in this channel | Manage Channels |
| `/today` | One summarised article from the last 24 hours | Everyone |
| `/week` | The AI's pick from the last 7 days | Everyone |
| `/top [count]` | Links to the latest articles (1-10, default 3) | Everyone |

The bot also replies "Meow" to any message that starts with "meow".

## How it works

1. Every 30 minutes the bot queries Crossref for articles from the configured journals and caches them in `seen.json`, keeping 30 days of history.
2. Missing abstracts are looked up on nature.com, then Europe PMC, then OpenAlex.
3. At the configured hour it posts the daily pick: the newest unposted article with an abstract. Five minutes later, on the configured weekday, it posts the weekly pick, chosen by the AI from the titles of recent candidates.
4. The AI summarises the abstract, and the article is recorded in `posted.json`.

If nothing new is available, an older article is shown instead.

## Requirements

- Python 3.10 or newer
- A Discord bot token
- An API key for an OpenAI-compatible AI service, such as [Groq](https://console.groq.com/)

Python packages (`requirements.txt`):

```
discord.py>=2.4
python-dotenv>=1.0
tzdata
```

`tzdata` is needed on systems without a system timezone database, such as Windows and Android/Termux.

## Setup

### 1. Create the Discord application

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications) and create a new application.
2. Open the **Bot** tab, reset and copy the token, and turn on the **Message Content Intent** (needed for the "meow" reply).
3. Open **OAuth2 → URL Generator**, tick the scopes `bot` and `applications.commands`, and tick the permissions **View Channels**, **Send Messages**, **Embed Links** and **Read Message History**.
4. Open the generated URL to add the bot to your server.

### 2. Install

```bash
git clone https://github.com/Tehkat/Schrodinger-s-Cat-DiscordBot.git
cd Schrodinger-s-Cat-DiscordBot

python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Configure

Copy the example file and fill in your token and API key:

```bash
cp .env.example .env            # Windows: copy .env.example .env
```

**Never commit your `.env` file or share your keys.** If one leaks, reset it straight away.

### 4. Run

```bash
python bot.py
```

You should see `Logged in as ...`. Then run `/subscribe` in a channel to start receiving digests.

## Configuration

Only `DISCORD_TOKEN`, `AI_API_KEY` and `AI_MODEL` are required.

| Variable | Default | Description |
|---|---|---|
| `DISCORD_TOKEN` | *(required)* | Your bot token |
| `AI_API_KEY` | *(required)* | Key for your AI service |
| `AI_MODEL` | *(required)* | Model name, e.g. `openai/gpt-oss-120b` |
| `AI_BASE_URL` | `https://api.openai.com/v1` | API address. For Groq: `https://api.groq.com/openai/v1` |
| `AI_FALLBACK_MODEL` | *(empty)* | Backup model if the main one is busy |
| `TIMEZONE` | `Africa/Johannesburg` | Timezone for the schedule ([list of names](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones)) |
| `DAILY_HOUR` | `8` | Hour (0-23) the daily pick is posted |
| `WEEKLY_DAY` | `0` | Day of the weekly pick (0 = Monday ... 6 = Sunday) |
| `WEEKLY_CANDIDATES` | `8` | Articles the AI chooses the weekly pick from |
| `CROSSREF_EMAIL` | *(empty)* | Contact email sent to Crossref |
| `STORE_PATH` | `seen.json` | Location of the article cache |
| `SUBS_PATH` | `subscribers.json` | Location of the subscribed-channel list |
| `POSTED_PATH` | `posted.json` | Location of the posted-article list |

To add or remove journals, edit the `JOURNALS` dictionary in `bot.py` (journal name → ISSNs).

## Files created at runtime

| File | Purpose |
|---|---|
| `seen.json` | Cache of recent article metadata (about 30 days) |
| `subscribers.json` | IDs of subscribed channels |
| `posted.json` | Links of the last 500 posted articles |

Add all three to `.gitignore`.

## Known limitations

- If the bot is offline at the scheduled time, that post is skipped rather than sent late.
- The main *Nature* journal covers all sciences, so some non-biology papers can appear.
- Crossref requests are capped at 100 articles per refresh.
- Crossref data can be delayed or incomplete.
- The posted-article list is shared by all channels, so different channels can receive different articles, and `/today` or `/week` in one affects the others.
- AI summaries can contain mistakes. Check the paper.

## Recommended `.gitignore`

```gitignore
.env
venv/
__pycache__/
seen.json
subscribers.json
posted.json
```

## Legal

- [Terms of Service](TERMS.md)
- [Privacy Policy](PRIVACY.md)

This project is not affiliated with or endorsed by Nature, Springer Nature, Crossref or Discord. Article titles and links belong to their respective publishers and authors.
