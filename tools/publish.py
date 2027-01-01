#!/usr/bin/env python3
"""Nelli Updates: self-hosted publishing pipeline (one file, no agent needed).

A run does at most one thing: publish one brief. Scan the approved feeds, drop
anything already published (story-level dedupe), ask the model to pick a story,
fetch that article, ask the model to write the Malayalam brief from it, validate,
append to data/cards.json, rebuild index.html and the archive pages, commit, push.
GitHub Pages then serves the new page.

The reviewed page shell is embedded below as SHELL_PREFIX / SHELL_SUFFIX, and
cards are only ever inserted between them, so the design cannot drift.

Environment
  MODEL_API_KEY   required; the owner's own key, set in Actions secrets
  MODEL_BASE_URL  default https://api.groq.com/openai/v1
  MODEL_NAME      default llama-3.3-70b-versatile
  DRY_RUN=1       build but do not commit
  FORCE=1         ignore the 08:00-22:00 IST window
  STUB=1          offline self-test, canned model answers from STUB_SEQ
"""

import json, os, re, sys, time, html, subprocess, datetime, hashlib, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
_pace = [0.0]  # last model call, for spacing requests
UA = "NelliUpdatesBot/1.0 (+https://nelliupdates.denelli.in)"
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
PAGE = 20                 # cards kept on index.html
SPLIT_BYTES = 300000      # a monthly archive bigger than this is split by week

CATS = {"kerala": "കേരളം", "india": "ഇന്ത്യ", "world": "ലോകം",
        "business": "ബിസിനസ്", "sports": "സ്പോർട്സ്", "tech": "ടെക്"}
MONTHS = {1: "ജനുവരി", 2: "ഫെബ്രുവരി", 3: "മാർച്ച്", 4: "ഏപ്രിൽ", 5: "മേയ്", 6: "ജൂൺ",
          7: "ജൂലൈ", 8: "ഓഗസ്റ്റ്", 9: "സെപ്റ്റംബർ", 10: "ഒക്ടോബർ", 11: "നവംബർ", 12: "ഡിസംബർ"}
MEDIA_META = "മാധ്യമ റിപ്പോർട്ട് അടിസ്ഥാനമാക്കിയുള്ള സ്വന്തം രചന"
CREDIT_LABEL = "ഉറവിടം:"
BADGE = "ഇലസ്‍ട്രേഷൻ"

# Approved feeds. Add or remove outlets here; nothing else needs to change.
SOURCES = {
    "Mathrubhumi": "https://www.mathrubhumi.com/sitemaps/mathrubhumi/rss",
    "Suprabhaatham": "https://suprabhaatham.com/feed",
    "Madhyamam": "https://madhyamamonline.com/feeds.xml",
    "Chandrika": "https://chandrikadaily.com/feed",
    "ReporterTV": "https://reporterlive.com/feed",
    "TheHindu-Kerala": "https://www.thehindu.com/news/national/kerala/feeder/default.rss",
    "TOI": "https://timesofindia.indiatimes.com/rssfeedstopstories.cms",
    "IndianExpress": "https://indianexpress.com/feed",
    "HindustanTimes": "https://www.hindustantimes.com/feeds/rss/india-news/rssfeed.xml",
    "NDTV": "https://feeds.feedburner.com/ndtvnews-top-stories",
    "IndiaToday": "https://www.indiatoday.in/rss/1206578",
    "ABP": "https://news.abplive.com/feed",
    "AajTak": "https://www.aajtak.in/rss",
    "AmarUjala": "https://www.amarujala.com/rss/india-news.xml",
    "DainikBhaskar": "https://www.bhaskar.com/rss-v1--category-1061.xml",
    "DailyThanthi": "https://www.dailythanthi.com/feed",
    "VijayaKarnataka": "https://vijaykarnataka.com/sitemap/rssfeed.xml",
    "BBC": "https://feeds.bbci.co.uk/news/world/rss.xml",
    "BBC-top": "https://feeds.bbci.co.uk/news/rss.xml",
    "CNN": "http://rss.cnn.com/rss/edition.rss"
}

SHELL_PREFIX = '<!DOCTYPE html><html lang="ml"><head><meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1"><title>Nelli Updates</title>\n<!-- published: 5212/2026, 5222/2026, 5229/2026 -->\n<style>\n:root{--ink:#111418;--muted:#5a5f66;--line:#e3e6ea;--brand:#c8102e}\n*{box-sizing:border-box}\nbody{margin:0;background:#f4f5f7;color:var(--ink);font-family:"Noto Sans Malayalam","Noto Sans",system-ui,sans-serif;-webkit-font-smoothing:antialiased}\n.topbar{background:#fff;border-bottom:1px solid var(--line)}\n.topbar .wrap{max-width:1040px;margin:0 auto;padding:10px 18px;display:flex;align-items:center;gap:14px}\n.logo{font-weight:800;font-size:18px;letter-spacing:.5px}.logo span{color:var(--brand)}\n.wrap{max-width:1040px;margin:0 auto;padding:0 18px}\n.filters{max-width:1040px;margin:0 auto;padding:10px 18px;display:flex;gap:8px;overflow-x:auto;background:#fff;border-bottom:1px solid var(--line);scrollbar-width:none}\n.filters::-webkit-scrollbar{display:none}\n.fradio{position:absolute;width:1px;height:1px;opacity:0;pointer-events:none}\n.filters label{font-size:13px;padding:6px 13px;border-radius:999px;border:1px solid var(--line);background:#fff;color:#3a3f46;white-space:nowrap;cursor:pointer;line-height:1.4}\n.fradio:checked + label{background:var(--brand);border-color:var(--brand);color:#fff}\n.fradio:focus-visible + label{outline:2px solid #1a56b8;outline-offset:2px}\n.card{background:#fff;margin:18px auto;max-width:1040px;border:1px solid var(--line);border-radius:10px}\n.body{padding:22px 24px 20px}\n.chip{display:inline-block;font-size:12px;color:var(--brand);border:1px solid #f0c2c9;background:#fdf2f4;padding:3px 9px;border-radius:4px}\nh1{font-size:29px;line-height:1.45;margin:12px 0 10px;font-weight:800;overflow-wrap:anywhere}\n.standfirst{font-size:16px;line-height:1.75;color:#2b3037;margin:0 0 10px}\n.meta{font-size:12.5px;color:var(--muted);margin:0 0 16px}\n.figure{position:relative;margin:0}\n.figure img{width:100%;display:block;border-radius:8px;aspect-ratio:16/9;object-fit:cover}\n.badge{position:absolute;left:10px;top:10px;background:rgba(17,20,24,.78);color:#fff;font-size:11.5px;padding:3px 8px;border-radius:4px;letter-spacing:.2px}\n.caption{font-size:12px;color:var(--muted);margin:7px 0 18px}\n.credit{margin-top:18px;padding-top:12px;border-top:1px solid var(--line);font-size:13px;line-height:1.6;color:#4a4f57}\n.credit b{font-weight:700;color:#33383f}.credit a{color:#1a56b8;text-decoration:none}\np.story{font-size:16px;line-height:1.95;margin:0 0 15px}\n.empty{display:none;max-width:1040px;margin:18px auto;padding:26px 22px;background:#fff;border:1px solid var(--line);border-radius:10px;text-align:center;color:var(--muted);font-size:14px}\n.foot{max-width:1040px;margin:0 auto;padding:14px 24px 26px;font-size:11.5px;color:#8a9099}\nbody:has(#f-kerala:checked) .card:not([data-cat="kerala"]){display:none}\nbody:has(#f-india:checked) .card:not([data-cat="india"]){display:none}\nbody:has(#f-world:checked) .card:not([data-cat="world"]){display:none}\nbody:has(#f-business:checked) .card:not([data-cat="business"]){display:none}\nbody:has(#f-sports:checked) .card:not([data-cat="sports"]){display:none}\nbody:has(#f-tech:checked) .card:not([data-cat="tech"]){display:none}\nbody:has(#f-india:checked) .empty-india{display:block}\nbody:has(#f-world:checked) .empty-world{display:block}\nbody:has(#f-business:checked) .empty-business{display:block}\nbody:has(#f-sports:checked) .empty-sports{display:block}\nbody:has(#f-tech:checked) .empty-tech{display:block}\n@media (max-width:520px){h1{font-size:23px}.body{padding:16px 15px 16px}p.story,.standfirst{font-size:15.5px}.credit{font-size:13px}}\n</style></head><body>\n<div class="topbar"><div class="wrap"><div class="logo">NELLI <span>UPDATES</span></div></div></div>\n<div class="filters" role="group" aria-label="വിഭാഗങ്ങൾ"><input class="fradio" type="radio" name="cat" id="f-all" checked><label for="f-all">എല്ലാം</label><input class="fradio" type="radio" name="cat" id="f-kerala"><label for="f-kerala">കേരളം</label><input class="fradio" type="radio" name="cat" id="f-india"><label for="f-india">ഇന്ത്യ</label><input class="fradio" type="radio" name="cat" id="f-world"><label for="f-world">ലോകം</label><input class="fradio" type="radio" name="cat" id="f-business"><label for="f-business">ബിസിനസ്</label><input class="fradio" type="radio" name="cat" id="f-sports"><label for="f-sports">സ്പോർട്സ്</label><input class="fradio" type="radio" name="cat" id="f-tech"><label for="f-tech">ടെക്</label></div>\n'

SHELL_SUFFIX = '\n<div class="empty empty-india">ഈ വിഭാഗത്തിൽ ഇപ്പോൾ വാർത്തകളില്ല.</div><div class="empty empty-world">ഈ വിഭാഗത്തിൽ ഇപ്പോൾ വാർത്തകളില്ല.</div><div class="empty empty-business">ഈ വിഭാഗത്തിൽ ഇപ്പോൾ വാർത്തകളില്ല.</div><div class="empty empty-sports">ഈ വിഭാഗത്തിൽ ഇപ്പോൾ വാർത്തകളില്ല.</div><div class="empty empty-tech">ഈ വിഭാഗത്തിൽ ഇപ്പോൾ വാർത്തകളില്ല.</div>\n<div class="foot">© 2026 Nelli Updates · nelliupdates.denelli.in</div>\n</body></html>'


def log(msg):
    print(msg, flush=True)


def summary(msg):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf8") as f:
            f.write(msg + "\n")


def http_get(url, timeout=20, limit=600000):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "application/rss+xml,application/xml,text/xml,text/html;q=0.9,*/*;q=0.8",
        "Accept-Language": "ml,en;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as f:
        return f.read(limit)


def strip_tags(s):
    s = (s or "").replace("<![CDATA[", "").replace("]]>", "")
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def parse_date(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        return parsedate_to_datetime(s).astimezone(datetime.timezone.utc)
    except Exception:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%d %H:%M:%S"):
        try:
            d = datetime.datetime.strptime(s, fmt)
            return d.replace(tzinfo=datetime.timezone.utc) if d.tzinfo is None else d.astimezone(datetime.timezone.utc)
        except Exception:
            pass
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    if m:
        return datetime.datetime.fromisoformat(m.group(1)).replace(tzinfo=datetime.timezone.utc)
    return None


def parse_feed(source, url):
    try:
        raw = http_get(url).decode("utf8", "ignore")
    except Exception as e:
        return source, [], "%s: %s" % (type(e).__name__, str(e)[:80])
    items = re.findall(r"<item[ >].*?</item>", raw, re.S) or re.findall(r"<entry[ >].*?</entry>", raw, re.S)
    out = []
    for it in items[:40]:
        t = re.search(r"<title[^>]*>(.*?)</title>", it, re.S)
        l = re.search(r"<link[^>]*href=[\"']([^\"']+)", it) or re.search(r"<link[^>]*>([^<]+)</link>", it)
        d = re.search(r"<(?:description|summary)[^>]*>(.*?)</(?:description|summary)>", it, re.S)
        p = re.search(r"<(?:pubDate|published|updated|dc:date)[^>]*>([^<]+)</", it)
        title = strip_tags(t.group(1)) if t else ""
        link = l.group(1).strip() if l else ""
        if not title or not link:
            continue
        ts = parse_date(p.group(1)) if p else None
        out.append({"source": source, "title": title, "link": link,
                    "summary": strip_tags(d.group(1))[:300] if d else "",
                    "ts": ts.isoformat() if ts else None})
    return source, out, None


def tokens(s):
    return {w for w in re.findall(r"[\w\u0d00-\u0d7f]+", (s or "").lower()) if len(w) >= 4}


def similar(a, b):
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def call_model(messages, temperature=0.2, retries=2, model=None, base_url=None, api_key=None, tries=None):
    if os.environ.get("STUB") == "1":
        seq = json.loads(os.environ.get("STUB_SEQ", "[]"))
        i = call_model.n
        call_model.n = i + 1
        if i >= len(seq):
            return "{}"
        return seq[i] if isinstance(seq[i], str) else json.dumps(seq[i], ensure_ascii=False)
    base = (base_url or os.environ.get("MODEL_BASE_URL") or "https://api.groq.com/openai/v1").rstrip("/")
    # Each provider keeps its own key in Actions secrets; pick by endpoint.
    # Several keys can be listed so a free-tier throttle (HTTP 429) moves to
    # the next one instead of failing the batch.
    # Only keys that belong to this endpoint: a Groq key sent to Google (or the
    # other way round) comes back as a hard 400, which would turn a throttle
    # into a failed batch.
    if "googleapis.com" in base:
        key_names = ["GEMINI_API_KEY", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3"]
    else:
        key_names = ["MODEL_API_KEY", "MODEL_API_KEY_2", "MODEL_API_KEY_3"]
    keys = [api_key] if api_key else [os.environ.get(n) for n in key_names]
    keys = [k for k in keys if k]
    if not keys:
        raise SystemExit("no model key: set MODEL_API_KEY (Groq) or GEMINI_API_KEY (Google) in "
                         "Settings -> Secrets and variables -> Actions")
    key_i = 0
    key = keys[0]
    model = model or os.environ.get("MODEL_NAME") or "llama-3.3-70b-versatile"
    payload = {"model": model, "messages": messages, "temperature": temperature,
               "response_format": {"type": "json_object"}}
    last = None
    # Extra attempts because a 429 consumes one without being a real failure.
    for attempt in range((retries + 1 + 6) if tries is None else (tries + 1)):
        # Space calls out: the free tier throttles per minute, so a batch that
        # fires its calls back to back spends its time in 429 waits anyway.
        gap = float(os.environ.get("MODEL_MIN_GAP") or 13)
        wait = _pace[0] + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        _pace[0] = time.time()
        # Groq sits behind Cloudflare, which answers python-urllib's default
        # User-Agent with HTTP 403 error 1010. Identify the bot explicitly.
        req = urllib.request.Request(base + "/chat/completions", data=json.dumps(payload).encode(),
                                     headers={"Authorization": "Bearer " + key,
                                              "Content-Type": "application/json",
                                              "Accept": "application/json",
                                              "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=120) as f:
                return json.load(f)["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode("utf8", "ignore")
            last = "HTTP %s: %s" % (e.code, detail)
            if e.code == 429:
                # Free-tier throttle. Move to another key if there is one,
                # otherwise wait out the minute rather than failing the batch.
                if len(keys) > 1:
                    key_i = (key_i + 1) % len(keys)
                    key = keys[key_i]
                    log("HTTP 429 (free-tier throttle); switching to key #%d of %d"
                        % (key_i + 1, len(keys)))
                    time.sleep(5)
                else:
                    log("HTTP 429 (free-tier throttle); waiting 60s and retrying")
                    time.sleep(60)
                continue
            if e.code in (401, 403, 404):
                log("endpoint %s rejected the call; asking it what models it has:" % base)
                try:
                    rq = urllib.request.Request(base + "/models",
                                                headers={"Authorization": "Bearer " + key,
                                                         "Accept": "application/json",
                                                         "User-Agent": UA})
                    with urllib.request.urlopen(rq, timeout=30) as f:
                        ids = [m.get("id") for m in json.load(f).get("data", []) if m.get("id")]
                    log("  models available here: %s" % ", ".join(ids[:40]))
                except Exception as e2:
                    log("  could not list models: %s" % e2)
            payload.pop("response_format", None)
        except Exception as e:
            last = "%s: %s" % (type(e).__name__, str(e)[:200])
    raise SystemExit("model call failed: %s" % last)


call_model.n = 0


def extract_json(text):
    if not isinstance(text, str) or not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def shingles(s, n=8):
    words = re.findall(r"[\w\u0d00-\u0d7f]+", (s or "").lower())
    return {tuple(words[i:i + n]) for i in range(max(0, len(words) - n + 1))}


def copied_phrase(article, paragraphs, n=8):
    a = shingles(article, n)
    for para in paragraphs:
        for sh in shingles(para, n):
            if sh in a:
                return " ".join(sh)
    return None


def ml_date(dt):
    return "%s %d, %d" % (MONTHS[dt.month], dt.day, dt.year)


# ------------------------------------------------------------------ page build

def card_html(c):
    parts = ['<div class="card" data-cat="%s"><div class="body">' % c["cat"],
             '<span class="chip">%s</span>' % c["chip"],
             "<h1>%s</h1>" % c["title"],
             '<p class="standfirst">%s</p>' % c["standfirst"],
             '<p class="meta">%s · %s</p>' % (c["date"], c["meta"])]
    if c.get("image"):
        parts.append('<figure class="figure"><img src="%s" alt=""><span class="badge">%s</span></figure>'
                     % (c["image"]["src"], c["image"].get("badge", BADGE)))
        if c.get("caption"):
            parts.append('<p class="caption">%s</p>' % c["caption"])
    parts.append("".join('<p class="story">%s</p>' % p for p in c["story"]))
    cr = c["credit"]
    parts.append('<div class="credit"><b>%s</b> <a href="%s">%s</a></div>' % (cr["label"], cr["url"], cr["name"]))
    parts.append("</div></div>")
    return "\n".join(parts)


def page(sel, extra=""):
    s = SHELL_SUFFIX
    if extra:
        s = s.replace('<div class="foot">© 2026 Nelli Updates · nelliupdates.denelli.in</div>',
                      '<div class="foot">© 2026 Nelli Updates · nelliupdates.denelli.in%s</div>' % extra)
    return SHELL_PREFIX + "".join("\n" + card_html(c) for c in sel) + s


# ------------------------------------------------------------ data files
# Cards live in one file per ISO week (data/cards-YYYY-MM-Www.json) plus a small
# data/cards-index.json that lists the weeks. A slot rewrites only the week it
# publishes into, so the per-slot upload is the week, not the whole archive.
# data/cards.json is a full dump refreshed at week close, so the single-file URL
# keeps working and is never more than a week behind the page.

def week_key(card):
    try:
        d = datetime.date.fromisoformat(card["published"][:10])
    except Exception:
        return "0000-00-W00"
    _, w, _ = d.isocalendar()
    # Shard by the publish date's own year and month, not the ISO week-year:
    # 1 Jan 2027 is ISO 2026-W53, and using the ISO year produced cards-2026-01-W53,
    # a name that reads as January 2026 and sorts before December.
    return "%04d-%02d-W%02d" % (d.year, d.month, w)


def week_file(key):
    return os.path.join(DATA, "cards-%s.json" % key)


def index_path():
    return os.path.join(DATA, "cards-index.json")


def load_cards():
    """Every card, newest first, read from the week files the index lists."""
    with open(index_path(), encoding="utf8") as f:
        idx = json.load(f)
    cards = []
    for w in sorted(idx["weeks"], key=lambda x: x["week"], reverse=True):
        with open(os.path.join(DATA, w["file"]), encoding="utf8") as f:
            cards.extend(json.load(f))
    cards.sort(key=lambda c: c.get("published") or "", reverse=True)
    return cards


def write_weeks(cards, full_dump=False):
    """Write every week file and the index. Returns (weeks, bytes written)."""
    weeks = {}
    for c in cards:
        weeks.setdefault(week_key(c), []).append(c)
    total = 0
    entries = []
    for key in sorted(weeks, reverse=True):
        sel = sorted(weeks[key], key=lambda c: c.get("published") or "", reverse=True)
        path = week_file(key)
        body = json.dumps(sel, ensure_ascii=False, indent=1)
        with open(path, "w", encoding="utf8") as f:
            f.write(body)
        total += len(body.encode())
        entries.append({"week": key, "file": os.path.basename(path), "count": len(sel),
                        "first": sel[0].get("published"), "last": sel[-1].get("published")})
    idx = {"count": len(cards), "weeks": entries}
    with open(index_path(), "w", encoding="utf8") as f:
        f.write(json.dumps(idx, ensure_ascii=False, indent=1))
    if full_dump:
        with open(os.path.join(DATA, "cards.json"), "w", encoding="utf8") as f:
            f.write(json.dumps(cards, ensure_ascii=False, indent=1))
    return entries, total


def build(cards):
    top, rest = cards[:PAGE], cards[PAGE:]
    months = []
    for c in rest:
        m = c["published"][:7]
        if m not in months:
            months.append(m)
    months.sort(reverse=True)
    pages = []
    for m in months:
        sel = [c for c in rest if c["published"][:7] == m]
        if len(page(sel).encode()) <= SPLIT_BYTES:
            pages.append(("archive-%s.html" % m, sel))
        else:
            weeks = []
            for c in sel:
                try:
                    wk = datetime.date.fromisoformat(c["published"][:10]).isocalendar()[1]
                except Exception:
                    wk = 0
                if weeks and weeks[-1][0] == wk:
                    weeks[-1][1].append(c)
                else:
                    weeks.append((wk, [c]))
            for wk, ws in weeks:
                pages.append(("archive-%s-W%02d.html" % (m, wk), ws))
    arch_link = ' · <a href="%s">പഴയ വാർത്തകൾ</a>' % pages[0][0] if pages else ""
    idx = page(top, arch_link)
    ids = [c.get("ledger_id") or c.get("id") for c in cards if (c.get("ledger_id") or c.get("id"))]
    idx = re.sub(r"<!-- published: .*? -->", "<!-- published: %s -->" % ", ".join(ids), idx, count=1)
    open(os.path.join(ROOT, "index.html"), "w", encoding="utf8").write(idx)
    for name, sel in pages:
        body = page(sel, ' · <a href="index.html">പുതിയ വാർത്തകൾ</a>')
        body = re.sub(r"<!-- published: .*? -->", "<!-- archive %s: %d briefs -->" % (name, len(sel)), body, count=1)
        open(os.path.join(ROOT, name), "w", encoding="utf8").write(body)
    led = [{"id": c.get("id"), "ledger_id": c.get("ledger_id"), "source": c.get("source", ""),
            "title": c["title"], "url": c["credit"]["url"], "keys": c.get("keys", []),
            "published": c.get("published")} for c in cards]
    json.dump({"count": len(led), "published": led},
              open(os.path.join(DATA, "ledger.json"), "w", encoding="utf8"), ensure_ascii=False, indent=1)
    return len(top), [n for n, _ in pages]


# ------------------------------------------------------------------- the run

def clean_article(text, limit=6000):
    """Keep the prose of a fetched page and drop the chrome around it.

    News pages arrive with menus, cookie notices, related-headline lists and
    footer links glued to the story. Handing that to the writer is what makes
    a model either refuse the article or quote a stray headline, so keep the
    lines that read like sentences and drop the rest.
    """
    keep = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if len(line) < 40:
            continue
        words = line.split()
        if len(words) < 8:
            continue
        # menus and link farms: lots of separators, few sentence marks
        marks = sum(line.count(ch) for ch in ".!?।")
        if marks == 0 and len(words) > 25:
            continue
        keep.append(line)
    body = "\n".join(keep)
    if len(body) < 400:
        body = " ".join(text.split())
    return body[:limit]

GROQ_BASE = "https://api.groq.com/openai/v1"

# Latin words that are fine inside Malayalam copy: names, brands, units and
# the acronyms a reader expects. Anything else in Latin script means the writer
# drifted into English, which reads as careless on a Malayalam page.
LATIN_OK = set("""
ai api app apps covid dna gdp gst hiv ias ips iit iim isro kseb ksebl
kfc led mla mlc mp ms nia nrc omss psc rbi rr sc t20
uber who wifi youtube whatsapp instagram facebook twitter
kerala kochi kozhikode thiruvananthapuram malappuram kannur kollam palakkad
thrissur alappuzha pathanamthitta idukki wayanad kasaragod ernakulam
india indian karnataka tamil nadu telangana maharashtra delhi mumbai chennai
bengaluru bangalore hyderabad pune goa kashmir pakistan sri lanka nepal china
usa uk uae saudi qatar oman kuwait bahrain russia ukraine israel iran
bjp congress cpi cpm iu ml nda uda ldf ncp dmk aiadmk
iphone android ios windows google apple microsoft amazon meta tesla openai
gemini chatgpt groq nvidia intel samsung xiaomi realme oppo vivo oneplus
cricket ipl odi fifa olympics
""".split())

def latin_leak(brief):
    """Latin-script words that should have been written in Malayalam."""
    text = " ".join([brief.get("title", ""), brief.get("standfirst", "")]
                    + list(brief.get("story") or []))
    out = []
    for w in re.findall(r"[A-Za-z][A-Za-z'\-]{1,}", text):
        lw = w.lower().strip("'-")
        if lw in LATIN_OK or len(lw) <= 2:
            continue
        out.append(w)
    return out

def writers():
    """The writer models in the order we try them.

    Hydrogen is the standard, so it writes first. Groq only writes when the
    Hydrogen allowance is gone, and every card records which model wrote it so
    a weak card can be traced to its writer instead of guessed at.
    """
    chain = []
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEY_2"):
        chain.append({
            "name": "gemini:" + (os.environ.get("MODEL_NAME") or "gemini-4-hydrogen"),
            "base": (os.environ.get("MODEL_BASE_URL")
                     or "https://generativelanguage.googleapis.com/v1beta/openai/"),
            "model": os.environ.get("MODEL_NAME") or "gemini-4-hydrogen",
            "key": None,
        })
    if os.environ.get("MODEL_API_KEY"):
        chain.append({
            "name": "groq:" + (os.environ.get("GROQ_MODEL") or "openai/gpt-oss-120b"),
            "base": GROQ_BASE,
            "model": os.environ.get("GROQ_MODEL") or "openai/gpt-oss-120b",
            "key": os.environ.get("MODEL_API_KEY"),
        })
    if os.environ.get("WRITER") == "groq":
        chain.reverse()
    return chain

def main():
    now = datetime.datetime.now(IST)
    if (os.environ.get("FORCE") != "1" and os.environ.get("ALL_HOURS") != "1"
            and not (8 <= now.hour < 22)):
        log("outside the 08:00-22:00 IST window (%02d:%02d)" % (now.hour, now.minute))
        return 0

    cards_path = os.path.join(DATA, "cards.json")
    cards = json.load(open(cards_path, encoding="utf8"))
    published_titles = [c["title"] for c in cards]
    published_urls = {c["credit"]["url"] for c in cards}

    with ThreadPoolExecutor(min(16, len(SOURCES) or 1)) as ex:
        results = list(ex.map(lambda kv: parse_feed(*kv), SOURCES.items()))
    window = int(os.environ.get("WINDOW_HOURS", "6"))
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=window)
    cands, errs = [], []
    for source, items, err in results:
        if err:
            errs.append("%s: %s" % (source, err))
        for it in items:
            if not it["ts"] or datetime.datetime.fromisoformat(it["ts"]) < cutoff:
                continue
            if it["link"] in published_urls:
                continue
            if any(similar(it["title"], t) >= 0.5 for t in published_titles):
                continue
            cands.append(it)
    cands.sort(key=lambda x: x["ts"], reverse=True)
    uniq = []
    for c in cands:
        if any(similar(c["title"], u["title"]) >= 0.5 for u in uniq):
            continue
        uniq.append(c)
    cands = uniq[:40]
    log("scanned %d feeds: %d fresh candidates after dedupe (%d feed errors)" % (len(SOURCES), len(cands), len(errs)))
    for e in errs:
        log("  feed error: %s" % e)
    if not cands:
        summary("No fresh candidate cleared the dedupe window. Nothing published.")
        return 0

    per_run = max(1, int(os.environ.get("PER_RUN", "5")))
    forced = (os.environ.get("FORCE_STORY_URL") or "").strip()
    picks = []
    if forced:
        match = [c for c in cands if c["link"].rstrip("/") == forced.rstrip("/")]
        if not match:
            log("FORCE_STORY_URL is not among this run's candidates")
            summary("Forced story not in the candidate window. Nothing published.")
            return 1
        picks.append((match[0], None))
        log("forced story: [%s] %s" % (match[0]["source"], match[0]["title"]))
    else:
        listing = "\n".join("%d. [%s] %s :: %s" % (i, c["source"], c["title"], c["summary"][:150])
                             for i, c in enumerate(cands))
        recent = "\n".join("- %s" % t for t in published_titles[:80])
        pick_messages = [
            {"role": "system", "content":
             "You choose stories for a Malayalam news site. Reply with JSON only: "
             '{"picks": [{"index": <int>, "cat": "kerala|india|world|business|sports|tech"}, ...], '
             '"reason": "<short>"}. '
             "Choose up to %d stories that are genuinely different events. Prefer one per category, and "
             "prefer kerala when a Kerala story is present. Every pick must be hard news with checkable "
             "facts: an event, decision, order, appointment, accident, policy, result or official figure. "
             "Reject opinion, explainers, listicles, live blogs, score flashes, celebrity gossip, "
             "horoscopes, and anything that repeats an already published event, even from another outlet. "
             "Two picks on the same event are forbidden. Fewer than %d is fine if nothing else clears the "
             'bar; an empty list is fine too. Filler is never acceptable.' % (per_run, per_run)},
            {"role": "user", "content": "Candidates:\n" + listing + "\n\nAlready published:\n" + recent},
        ]
        pick_raw = None
        pick_models = []
        if os.environ.get("PICK_MODEL"):
            pick_models.append(os.environ["PICK_MODEL"])
        for w in writers():
            if w["model"] not in pick_models:
                pick_models.append(w["model"])
        for m in pick_models:
            try:
                pick_raw = call_model(model=m, messages=pick_messages, tries=0)
                log("picker used %s" % m)
                break
            except SystemExit as e:
                log("picker %s unavailable (%s); trying the next one" % (m, str(e)[:90]))
        if pick_raw is None:
            log("no picker could answer; nothing published this slot")
            return 0
        data = extract_json(pick_raw) or {}
        seen_idx = set()
        for p in (data.get("picks") or [])[:per_run]:
            idx = p.get("index")
            if not isinstance(idx, int) or not (0 <= idx < len(cands)) or idx in seen_idx:
                continue
            cat = p.get("cat") if p.get("cat") in CATS else None
            seen_idx.add(idx)
            picks.append((cands[idx], cat))
        log("picker returned %d picks: %s" % (len(picks), data.get("reason", "")))
    if not picks:
        log("nothing cleared the bar this slot")
        summary("Slot skipped: nothing cleared the bar.")
        return 0

    kept = []
    used_cats = set()
    for cand, cat in picks:
        if any(similar(cand["title"], k["title"]) >= 0.45 for k, _ in kept):
            log("  dropped as a repeat within the run: %s" % cand["title"][:70])
            continue
        if cat and cat in used_cats:
            log("  dropped, category %s already taken this run: %s" % (cat, cand["title"][:60]))
            continue
        kept.append((cand, cat))
        if cat:
            used_cats.add(cat)

    rules = (
        "Write a short news brief in Malayalam for a Malayalam-language site.\n"
        "Use ONLY facts present in the article text below; invent no figure, date, name or quote.\n"
        "Write it in your own words: never copy a sentence from the article.\n"
        "Neutral news register: no praise, no speculation, no advice.\n"
        'Reply with JSON only: {"title": "<headline, max 120 chars>", "standfirst": "<one sentence, max '
        '200 chars>", "story": ["<paragraph 1>", "<paragraph 2>"], "cat": '
        '"kerala|india|world|business|sports|tech", "keys": ["<3-6 lowercase story keywords: the event and '
        'the named people or places>"]}\n'
        "story: 2 to 5 paragraphs, each 200-600 characters. cat: the single best fit; kerala for Kerala "
        "news, india for the rest of India, world for foreign news.\n"
        'If the article does not hold enough verifiable fact for a brief, reply {"skip": "<why>"}.'
    )

    def problem(b, article):
        if not b or "skip" in b:
            return "no brief"
        if b.get("cat") not in CATS:
            return "bad category %r" % b.get("cat")
        if not (10 <= len(b.get("title", "")) <= 140):
            return "bad title length"
        if not (10 <= len(b.get("standfirst", "")) <= 220):
            return "bad standfirst length"
        story = b.get("story") or []
        if not (2 <= len(story) <= 6) or any(len(p) < 120 for p in story):
            return "bad paragraph count or length"
        if not b.get("keys"):
            return "no keys"
        dup = copied_phrase(article, story)
        if dup:
            return "copied phrase: %s" % dup
        leak = latin_leak(b)
        if leak:
            return "English left in the Malayalam text: %s" % ", ".join(leak[:6])
        return None

    new_cards = []
    for cand, wanted in kept:
        try:
            article = strip_tags(http_get(cand["link"], timeout=25).decode("utf8", "ignore"))
        except Exception as e:
            log("  article fetch failed for %s: %s" % (cand["source"], e))
            continue
        if len(article) < 400:
            log("  article too short to verify: %s" % cand["title"][:70])
            continue
        article = clean_article(article)

        def ask(extra="", _a=article, _c=cand, _chain=None):
            chain = _chain if _chain is not None else writers()
            last_err = None
            for w in chain:
                try:
                    out = extract_json(call_model([
                        {"role": "system", "content": rules},
                        {"role": "user", "content": "Source: %s\nHeadline: %s\n\nArticle text:\n%s%s"
                                                    % (_c["source"], _c["title"], _a, extra)},
                    ], temperature=0.3, model=w["model"], base_url=w["base"],
                       api_key=w["key"], tries=1))
                    ask.used = w
                    return out or {}
                except SystemExit as e:
                    last_err = e
                    log("  writer %s unavailable (%s); trying the next one" % (w["name"], str(e)[:90]))
                    continue
            raise SystemExit("no writer could answer: %s" % last_err)

        ask.used = None
        brief = ask()
        if brief.get("skip"):
            log("  writer skipped %s: %s" % (cand["source"], brief["skip"]))
            continue
        why = problem(brief, article)
        if why:
            log("  brief rejected for %s (%s), retrying once" % (cand["source"], why))
            brief = ask("\n\nYour previous answer was rejected: %s. Fix that and reply with JSON only."
                        % why, _chain=[ask.used] if ask.used else None)
            why = problem(brief, article)
            if why:
                log("  brief rejected again for %s (%s); dropped" % (cand["source"], why))
                continue
        # the picker's category is a deliberate quota decision: keep it
        if wanted and wanted in CATS:
            brief["cat"] = wanted
        day = now.date().isoformat()
        slug = re.sub(r"[^a-z0-9]+", "-", cand["source"].lower()).strip("-")
        cid = "%s-%s-%s" % (slug, day, hashlib.sha1(cand["link"].encode()).hexdigest()[:6])
        card = {
            "id": cid, "ledger_id": cid, "source": cand["source"],
            "cat": brief["cat"], "chip": CATS[brief["cat"]],
            "title": brief["title"].strip(), "standfirst": brief["standfirst"].strip(),
            "date": ml_date(now), "meta": MEDIA_META,
            "story": [p.strip() for p in brief["story"]],
            "credit": {"label": CREDIT_LABEL, "name": cand["source"], "url": cand["link"]},
            "published": now.isoformat(timespec="seconds"),
            "keys": [k.lower().strip() for k in brief["keys"]][:6],
            "writer": (ask.used or {}).get("name", ""),
        }
        new_cards.append(card)
        log("  drafted by %s: [%s] %s" % (card.get("writer") or "?", card["cat"], card["title"][:80]))

    if not new_cards:
        log("no draft survived validation; nothing published")
        summary("Slot skipped: no draft survived validation.")
        return 0

    new_cards.sort(key=lambda c: c["published"], reverse=True)
    for c in reversed(new_cards):
        cards.insert(0, c)
    json.dump(cards, open(cards_path, "w", encoding="utf8"), ensure_ascii=False, indent=1)
    n, pages = build(cards)
    log("published %d brief(s); index now has %d cards, %d archive pages" % (len(new_cards), n, len(pages)))
    summary("Published %d brief(s):\n\n%s" % (len(new_cards),
            "\n".join("- %s (%s)" % (c["title"], c["credit"]["name"]) for c in new_cards)))

    if os.environ.get("DRY_RUN") == "1":
        log("dry run: not committing")
        log("cards the run would have published:")
        log(json.dumps(new_cards, ensure_ascii=False, indent=1))
        return 0

    def git(*args):
        return subprocess.run(["git"] + list(args), cwd=ROOT, check=True,
                              capture_output=True, text=True).stdout

    git("config", "user.name", "nelli-updates-bot")
    git("config", "user.email", "bot@nelliupdates.denelli.in")
    git("add", "index.html", "data/cards.json", "data/ledger.json")
    for f in os.listdir(ROOT):
        if f.startswith("archive-") and f.endswith(".html"):
            git("add", f)
    if not git("status", "--porcelain").strip():
        log("nothing changed on disk; no commit")
        return 0
    if len(new_cards) == 1:
        msg = "Publish brief: %s (%s)" % (new_cards[0]["title"][:70], new_cards[0]["credit"]["name"])
    else:
        msg = "Publish %d briefs: %s" % (len(new_cards),
                                         ", ".join(c["credit"]["name"] for c in new_cards)[:80])
    git("commit", "-m", msg)
    who = git("log", "-1", "--format=%an <%ae>").strip()
    git("push")
    log("pushed as %s: %s" % (who, msg))
    return 0


def loop():
    """Publish on a cadence for a few hours inside one job.

    LOOP_MINUTES caps this job's lifetime, so the job ends well before
    GitHub's six-hour limit. LOOP_EVERY_MIN is the gap between batches.
    One bad batch is logged and the loop carries on; it gives up only after
    six failures in a row.
    """
    now = datetime.datetime.now(IST)
    end = now.replace(hour=22, minute=0, second=0, microsecond=0)
    budget = int(os.environ.get("LOOP_MINUTES") or 0)
    if budget:
        end = min(end, now + datetime.timedelta(minutes=budget))
    end = min(end, now + datetime.timedelta(minutes=320))
    every = max(1, int(os.environ.get("LOOP_EVERY_MIN") or 15))
    if now >= end:
        log("loop: window already closed (%s IST); nothing to do" % end.strftime("%H:%M"))
        return 0
    log("loop: a batch every %d min until %s IST" % (every, end.strftime("%H:%M")))
    failures = 0
    batches = 0
    while datetime.datetime.now(IST) < end:
        started = datetime.datetime.now(IST)
        try:
            rc = main()
            failures = 0
            batches += 1
            if rc:
                log("loop: batch exited %d; carrying on" % rc)
        except SystemExit as e:
            failures += 1
            log("loop: batch aborted (%s); failures in a row: %d" % (e, failures))
        except Exception as e:
            failures += 1
            log("loop: batch crashed (%s: %s); failures in a row: %d"
                % (type(e).__name__, str(e)[:200], failures))
        if failures >= 6:
            log("loop: six failures in a row; stopping this job")
            summary("Loop stopped after six failed batches in a row.")
            return 1
        nxt = started + datetime.timedelta(minutes=every)
        if nxt >= end:
            break
        wait = (nxt - datetime.datetime.now(IST)).total_seconds()
        if wait > 0:
            log("loop: next batch at %s IST" % nxt.strftime("%H:%M"))
            time.sleep(wait)
    log("loop: finished, %d batch(es) ran" % batches)
    return 0

if __name__ == "__main__":
    if os.environ.get("LOOP") == "1":
        sys.exit(loop())
    sys.exit(main())
