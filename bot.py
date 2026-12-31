import asyncio
import datetime as dt
import json
import os
import re
import html
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.environ["DISCORD_TOKEN"]
AI_API_KEY = os.environ["AI_API_KEY"]
AI_BASE_URL = os.getenv("AI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
AI_MODEL = os.environ["AI_MODEL"]
AI_FALLBACK_MODEL = os.getenv("AI_FALLBACK_MODEL", "")  # optional backup if the main model is overloaded
TZ = ZoneInfo(os.getenv("TIMEZONE", "Africa/Johannesburg"))
DAILY_HOUR = int(os.getenv("DAILY_HOUR", "8"))        # 08:00 local time
WEEKLY_DAY = int(os.getenv("WEEKLY_DAY", "0"))        # 0 = Monday ... 6 = Sunday
DAILY_MAX = int(os.getenv("DAILY_MAX", "15"))         # used by /top style lists
WEEKLY_MAX = int(os.getenv("WEEKLY_MAX", "25"))
FALLBACK_COUNT = int(os.getenv("FALLBACK_COUNT", "5"))
WEEKLY_CANDIDATES = int(os.getenv("WEEKLY_CANDIDATES", "8"))  # articles the AI picks from

STORE = Path(os.getenv("STORE_PATH", "seen.json"))
SUBS = Path(os.getenv("SUBS_PATH", "subscribers.json"))
POSTED = Path(os.getenv("POSTED_PATH", "posted.json"))
KEEP_DAYS = 30


# ---------- storage ----------
def load_store() -> dict:
    if STORE.exists():
        return json.loads(STORE.read_text(encoding="utf-8"))
    return {}


def save_store(store: dict) -> None:
    STORE.write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")


def load_subs() -> list[int]:
    if SUBS.exists():
        return json.loads(SUBS.read_text(encoding="utf-8"))
    return []


def save_subs(subs: list[int]) -> None:
    SUBS.write_text(json.dumps(subs), encoding="utf-8")


def load_posted() -> list[str]:
    if POSTED.exists():
        return json.loads(POSTED.read_text(encoding="utf-8"))
    return []


def save_posted(posted: list[str]) -> None:
    POSTED.write_text(json.dumps(posted[-500:]), encoding="utf-8")


async def broadcast(title: str, days: int, weekly: bool = False):
    for channel_id in load_subs():
        try:
            channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
            await post_digest(channel, title, days, weekly)
        except Exception as exc:
            print(f"Could not post to {channel_id}:", exc)


# ---------- feed ----------
# Nature's own RSS sits behind a browser check, so we use Crossref (free API for programs).
JOURNALS = {
    "Nature": ["0028-0836", "1476-4687"],
    "Nature Microbiology": ["2058-5276"],
    "Nature Cell Biology": ["1465-7392", "1476-4679"],
    "Nature Genetics": ["1061-4036", "1546-1718"],
    "Nature Immunology": ["1529-2908", "1529-2916"],
    "Nature Methods": ["1548-7091", "1548-7105"],
    "Nature Neuroscience": ["1097-6256", "1546-1726"],
    "Nature Structural & Molecular Biology": ["1545-9993", "1545-9985"],
    "Nature Ecology & Evolution": ["2397-334X"],
    "Nature Chemical Biology": ["1552-4450", "1552-4469"],
    "Nature Biotechnology": ["1087-0156", "1546-1696"],
}
LOOKBACK_DAYS = 14
CROSSREF_EMAIL = os.getenv("CROSSREF_EMAIL", "")
SKIP_TITLES = re.compile(r"^(author|publisher) correction|^retraction note", re.I)
UA = "nature-discord-bot/1.0 (personal use" + (f"; mailto:{CROSSREF_EMAIL}" if CROSSREF_EMAIL else "") + ")"
UA_BROWSER = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)


def http_json(url: str, headers: dict | None = None, data: bytes | None = None, quiet: bool = False) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})}, data=data)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        if not quiet:
            print(f"HTTP {exc.code} from {url.split('?')[0]}: {body}")
        raise


def clean_abstract(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"^\s*abstract\s*[:.]?\s*", "", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip()


def fetch_feed() -> list[dict]:
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    issns = [i for lst in JOURNALS.values() for i in lst]
    filters = ",".join(
        [f"issn:{i}" for i in issns] + ["type:journal-article", f"from-created-date:{since}"]
    )
    params = {
        "filter": filters,
        "sort": "created",
        "order": "desc",
        "rows": "100",
        "select": "DOI,title,container-title,created,URL,abstract",
    }
    if CROSSREF_EMAIL:
        params["mailto"] = CROSSREF_EMAIL
    data = http_json("https://api.crossref.org/works?" + urllib.parse.urlencode(params))

    items = []
    for w in data["message"]["items"]:
        title = re.sub(r"<[^>]+>", "", (w.get("title") or ["Untitled"])[0]).strip()
        if SKIP_TITLES.search(title):
            continue
        created = dt.datetime.fromisoformat(w["created"]["date-time"].replace("Z", "+00:00"))
        items.append(
            {
                "title": title,
                "link": w.get("URL") or f"https://doi.org/{w['DOI']}",
                "doi": w["DOI"],
                "published": created.isoformat(),
                "source": (w.get("container-title") or [""])[0],
                "abstract": clean_abstract(w.get("abstract", "")),
            }
        )
    print(f"Crossref returned {len(items)} articles")
    return items


def fetch_abstract_openalex(doi: str) -> str:
    """Fallback when Crossref has no abstract."""
    try:
        data = http_json(f"https://api.openalex.org/works/doi:{urllib.parse.quote(doi)}", quiet=True)
        inv = data.get("abstract_inverted_index") or {}
        words = sorted((pos, word) for word, positions in inv.items() for pos in positions)
        return clean_abstract(" ".join(w for _, w in words))
    except Exception:
        return ""


def fetch_abstract_europepmc(doi: str) -> str:
    try:
        q = urllib.parse.urlencode({"query": f'DOI:"{doi}"', "resultType": "core", "format": "json"})
        data = http_json("https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + q, quiet=True)
        res = data.get("resultList", {}).get("result", [])
        return clean_abstract(res[0].get("abstractText", "")) if res else ""
    except Exception:
        return ""


def fetch_abstract_nature(doi: str) -> tuple[str, str]:
    """
    Fetch abstract and social preview image from the Nature article page.
    Tries three strategies in order:
      1. Parse <div/section data-title="Abstract"> from the article HTML
      2. Parse JSON-LD structured data embedded in the page
      3. Fall back to meta tag content (og:description / dc.description)
    Also grabs og:image for free while the page is already fetched.
    Returns (abstract, image_url).
    """
    try:
        slug = doi.split("/", 1)[1] if "/" in doi else doi
        url = f"https://www.nature.com/articles/{slug}"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": UA_BROWSER,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
                "Accept-Encoding": "identity",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            page = resp.read().decode("utf-8", errors="replace")
    except Exception as exc:
        print(f"  fetch_abstract_nature HTTP error for {doi}: {exc}")
        return "", ""

    # Grab og:image while we have the page — free, no extra request
    image_url = ""
    m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']*)["\']', page, re.I)
    if m:
        image_url = html.unescape(m.group(1))

    # Strategy 1: data-title="Abstract" section (most reliable)
    m = re.search(
        r'<(?:div|section)[^>]+data-title=["\']Abstract["\'][^>]*>(.*?)</(?:div|section)>',
        page,
        re.I | re.S,
    )
    if m:
        text = clean_abstract(m.group(1))
        if len(text) > 80:
            print(f"  fetch_abstract_nature strategy 1 OK for {doi}")
            return text, image_url

    # Strategy 2: JSON-LD structured data
    for ld_block in re.finditer(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        page,
        re.I | re.S,
    ):
        try:
            obj = json.loads(ld_block.group(1))
            if isinstance(obj, list):
                obj = obj[0]
            desc = obj.get("description") or obj.get("abstract") or ""
            text = clean_abstract(desc)
            if len(text) > 80:
                print(f"  fetch_abstract_nature strategy 2 (JSON-LD) OK for {doi}")
                return text, image_url
        except Exception:
            continue

    # Strategy 3: meta tags
    for pat in (
        r'<meta[^>]+name=["\']dc\.description["\'][^>]+content=["\']([^"\']*)["\']',
        r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']*)["\']',
        r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']*)["\']',
    ):
        m = re.search(pat, page, re.I)
        if m:
            text = clean_abstract(html.unescape(m.group(1)))
            if len(text) > 80:
                print(f"  fetch_abstract_nature strategy 3 (meta) OK for {doi}")
                return text, image_url

    print(f"  fetch_abstract_nature: no abstract found for {doi}")
    # Return image_url even if no abstract — still useful
    return "", image_url


def fetch_abstract(doi: str) -> tuple[str, str]:
    """Returns (abstract, image_url). Image only available from Nature page."""
    text, image_url = fetch_abstract_nature(doi)
    if text:
        return text, image_url
    # Other sources don't provide an image but may have the abstract
    for fn in (fetch_abstract_europepmc, fetch_abstract_openalex):
        text = fn(doi)
        if text:
            return text, image_url  # keep image_url if Nature page loaded but had no abstract
    return "", image_url


def doi_of(item: dict) -> str:
    if item.get("doi"):
        return item["doi"]
    m = re.search(r"10\.\d{4,9}/\S+", item["link"])
    return m.group(0) if m else ""


async def refresh_store() -> dict:
    store = load_store()
    try:
        items = await asyncio.to_thread(fetch_feed)
    except Exception as exc:
        print("Feed refresh failed:", exc)
        return store
    for it in items:
        if it["link"]:
            if it["link"] in store:
                # backfill abstract/doi on older entries
                store[it["link"]].setdefault("doi", it["doi"])
                if not store[it["link"]].get("abstract"):
                    store[it["link"]]["abstract"] = it["abstract"]
            else:
                store[it["link"]] = it
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=KEEP_DAYS)
    store = {k: v for k, v in store.items() if dt.datetime.fromisoformat(v["published"]) >= cutoff}
    save_store(store)
    return store


def recent(store: dict, days: int, limit: int) -> tuple[list[dict], int]:
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
    hits = [v for v in store.values() if dt.datetime.fromisoformat(v["published"]) >= cutoff]
    hits.sort(key=lambda v: v["published"], reverse=True)
    return hits[:limit], len(hits)


def latest(store: dict, n: int) -> list[dict]:
    items = sorted(store.values(), key=lambda v: v["published"], reverse=True)
    return items[:n]


# ---------- AI ----------
def ask_claude(prompt: str, max_tokens: int = 400) -> str:
    models = [AI_MODEL] + ([AI_FALLBACK_MODEL] if AI_FALLBACK_MODEL else [])
    delays = [0, 3, 8, 20, 40]  # seconds to wait before each attempt
    last_exc = None
    for attempt, delay in enumerate(delays):
        if delay:
            time.sleep(delay)
        model = models[min(attempt // 2, len(models) - 1)]  # switch to fallback after 2 tries
        body = json.dumps(
            {
                "model": model,
                "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": prompt}],
            }
        ).encode("utf-8")
        try:
            data = http_json(
                f"{AI_BASE_URL}/chat/completions",
                headers={
                    "Authorization": f"Bearer {AI_API_KEY}",
                    "content-type": "application/json",
                },
                data=body,
            )
            return data["choices"][0]["message"]["content"].strip()
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code not in (429, 500, 502, 503, 504):
                raise  # a real error (bad key, bad model): retrying won't help
            print(f"AI busy (HTTP {exc.code}), retrying...")
    raise last_exc


def summarize(item: dict) -> str:
    prompt = (
        "Summarize this research paper for a curious general reader in 3-4 plain sentences "
        "(under 90 words): what they did, what they found, why it matters. "
        "Use ONLY the abstract below, add no outside facts, and output just the summary.\n\n"
        f"Title: {item['title']}\nJournal: {item['source']}\n\nAbstract: {item['abstract']}"
    )
    return ask_claude(prompt, 1500)


def pick_best(cands: list[dict]) -> dict:
    listing = "\n".join(f"{i + 1}. [{c['source']}] {c['title']}" for i, c in enumerate(cands))
    prompt = (
        "Below are this week's biology papers. Pick the single most significant or broadly "
        "interesting one. Reply with only its number.\n\n" + listing
    )
    try:
        m = re.search(r"\d+", ask_claude(prompt, 500))
        idx = int(m.group(0)) - 1 if m else 0
        return cands[idx] if 0 <= idx < len(cands) else cands[0]
    except Exception as exc:
        print("Pick failed, using newest:", exc)
        return cands[0]


async def gather_with_abstracts(items: list[dict], want: int) -> list[dict]:
    out = []
    lookups = 0
    for it in items:
        doi = doi_of(it)
        if doi.startswith("10.1038/d41586"):
            continue  # Nature news/comment pieces: no abstract
        if not it.get("abstract") and doi:
            if lookups >= 15:
                break
            lookups += 1
            abstract, image_url = await asyncio.to_thread(fetch_abstract, doi)
            print(f"Abstract fetch for {doi}: {'OK (' + str(len(abstract)) + ' chars)' if abstract else 'EMPTY'}")
            it["abstract"] = abstract
            it["image_url"] = image_url
        if it.get("abstract"):
            out.append(it)
        if len(out) >= want:
            break
    return out


# ---------- formatting ----------
def build_embeds(title: str, items: list[dict], total: int, note: str = "") -> list[discord.Embed]:
    if not items:
        return [discord.Embed(title=title, description="Couldn't load any articles from the feed right now.", colour=0x2E7D32)]
    lines = [f"*{note}*\n"] if note else []
    for it in items:
        src = f" — *{it['source']}*" if it["source"] else ""
        lines.append(f"• [{it['title']}]({it['link']}){src}")

    embeds, chunk = [], ""
    for line in lines:
        if len(chunk) + len(line) + 1 > 3900:
            embeds.append(chunk)
            chunk = ""
        chunk += line + "\n"
    embeds.append(chunk)

    out = []
    for i, text in enumerate(embeds):
        out.append(
            discord.Embed(
                title=title if i == 0 else None,
                description=text,
                colour=0x2E7D32,
                url="https://www.nature.com/subjects/biological-sciences" if i == 0 else None,
            )
        )
    footer = f"Showing {len(items)} of {total}" if total > len(items) else f"{len(items)} articles"
    out[-1].set_footer(text=f"{footer} • Nature Portfolio via Crossref")
    return out


async def send_embeds(target, embeds):
    for i in range(0, len(embeds), 10):
        await target.send(embeds=embeds[i : i + 10])


async def post_digest(target, title: str, days: int, weekly: bool = False):
    store = await refresh_store()
    posted = load_posted()

    items, _ = recent(store, days, 60)
    fresh = [i for i in items if i["link"] not in posted]
    note = ""
    if not fresh:
        window = "24 hours" if days == 1 else f"{days} days"
        note = f"Nothing new in the last {window}, so here's the latest article instead."
        pool = latest(store, 20)
        fresh = [i for i in pool if i["link"] not in posted] or pool
    if not fresh:
        await target.send(embed=discord.Embed(title=title, description="Couldn't load any articles right now.", colour=0x2E7D32))
        return

    cands = await gather_with_abstracts(fresh, WEEKLY_CANDIDATES if weekly else 1)
    ok = True
    if not cands:
        # No abstract found anywhere — post the link with an honest message
        chosen = next((i for i in fresh if not doi_of(i).startswith("10.1038/d41586")), fresh[0])
        summary = (
            "No abstract could be retrieved for this paper from Crossref, Europe PMC, "
            "OpenAlex, or the Nature website. Follow the link to read more."
        )
    else:
        chosen = await asyncio.to_thread(pick_best, cands) if weekly and len(cands) > 1 else cands[0]
        try:
            summary = await asyncio.to_thread(summarize, chosen)
        except Exception as exc:
            print("Summary failed:", exc)
            summary = "Couldn't generate a summary right now — follow the link to read the abstract."
            ok = False  # don't mark as posted, so it can be retried

    description = (f"*{note}*\n\n" if note else "") + summary
    embed = discord.Embed(title=chosen["title"], url=chosen["link"], description=description, colour=0x2E7D32)
    embed.set_author(name=title)
    embed.set_footer(text=f"{chosen['source']} • Summary by AI, check the paper for details")
    if chosen.get("image_url"):
        embed.set_image(url=chosen["image_url"])
    await target.send(embed=embed)

    if ok:
        posted.append(chosen["link"])
        save_posted(posted)


# ---------- bot ----------
class NatureBot(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True  # needed to read "meow"
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        await self.tree.sync()
        poll_feed.start()
        daily_digest.start()
        weekly_digest.start()

    async def on_message(self, message):
        if message.author == self.user:
            return

        if message.content.lower().startswith("meow"):
            await message.channel.send("Meow")


bot = NatureBot()


@tasks.loop(minutes=30)
async def poll_feed():
    try:
        await refresh_store()
    except Exception as exc:
        print("Feed refresh failed:", exc)


@tasks.loop(time=dt.time(hour=DAILY_HOUR, minute=0, tzinfo=TZ))
async def daily_digest():
    today = dt.datetime.now(TZ).strftime("%a %d %b")
    await broadcast(f"🧬 Daily biology pick — {today}", 1)


@tasks.loop(time=dt.time(hour=DAILY_HOUR, minute=5, tzinfo=TZ))
async def weekly_digest():
    if dt.datetime.now(TZ).weekday() != WEEKLY_DAY:
        return
    await broadcast("🧬 Weekly biology pick — best of the last 7 days", 7, weekly=True)


@poll_feed.before_loop
@daily_digest.before_loop
@weekly_digest.before_loop
async def _wait():
    await bot.wait_until_ready()


@bot.tree.command(name="subscribe", description="Send the daily and weekly digests to this channel")
@app_commands.default_permissions(manage_channels=True)
async def subscribe(interaction: discord.Interaction):
    subs = load_subs()
    if interaction.channel_id in subs:
        await interaction.response.send_message("This channel is already subscribed.", ephemeral=True)
        return
    subs.append(interaction.channel_id)
    save_subs(subs)
    await interaction.response.send_message(
        f"✅ Subscribed. Daily pick at {DAILY_HOUR:02d}:00, weekly pick on "
        f"{['Mon','Tue','Wed','Thu','Fri','Sat','Sun'][WEEKLY_DAY]} ({TZ.key})."
    )


@bot.tree.command(name="unsubscribe", description="Stop digests in this channel")
@app_commands.default_permissions(manage_channels=True)
async def unsubscribe(interaction: discord.Interaction):
    subs = load_subs()
    if interaction.channel_id not in subs:
        await interaction.response.send_message("This channel isn't subscribed.", ephemeral=True)
        return
    subs.remove(interaction.channel_id)
    save_subs(subs)
    await interaction.response.send_message("🛑 Unsubscribed this channel.")


@bot.tree.command(name="today", description="One summarized biology article from the last 24 hours")
async def today(interaction: discord.Interaction):
    await interaction.response.defer()
    await post_digest(interaction.followup, "🧬 Last 24 hours", 1)


@bot.tree.command(name="week", description="The best summarized biology article from the last 7 days")
async def week(interaction: discord.Interaction):
    await interaction.response.defer()
    await post_digest(interaction.followup, "🧬 Last 7 days", 7, weekly=True)


@bot.tree.command(name="top", description="Show the latest articles (default 3)")
@app_commands.describe(count="How many articles to show (1-10)")
async def top(interaction: discord.Interaction, count: app_commands.Range[int, 1, 10] = 3):
    await interaction.response.defer()
    store = await refresh_store()
    items = latest(store, count)
    await send_embeds(interaction.followup, build_embeds(f"🧬 Latest {count} articles", items, len(items)))


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user}")


bot.run(TOKEN)