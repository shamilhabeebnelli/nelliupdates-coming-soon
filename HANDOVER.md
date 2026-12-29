# Nelli Updates: how this site publishes

A short note for whoever publishes next. The site is a single HTML page built from the card data, served by GitHub Pages at https://nelliupdates.denelli.in/ from this repo (`main`). There is also a longer historical handover in the agent's files; this file is the working summary and lives with the code.

**Card data is one file per ISO week** (since 29 December 2026): `data/cards-YYYY-MM-Www.json`, plus `data/cards-index.json`, which lists the weeks and their counts. A publish run rewrites only the week it publishes into, so the upload is a few hundred KB instead of the whole archive. `data/cards.json` is a full dump refreshed at week close and is not read by the page. Archive pages are now weekly too (`archive-YYYY-MM-Www.html`, split threshold 300KB), so a run uploads only the current week's page. **The current week's file is committed with every slot**, so the repo always holds the truth and a fresh clone can rebuild the page exactly; on 29 December a slot rebuilt from a week file that was a week stale and dropped two live cards. At week close, and on the last slot of a month, refresh the full dump as well. If the week files and the page ever disagree, the page is right and the data is fixed to match it.

**Code goes in the same batch as the data it produces.** On 29 December the code that writes the week files was left out of the migration commit while its output was committed; the next run's `git reset --hard` threw the change away and the build died on a missing function, with the site already live on files the repo could no longer rebuild. Commit the code and its data together, and check the code's blob the same way you check the page's.

## The one command

```
python3 tools/publish.py            # scan feeds, pick, write, validate, commit, push
DRY_RUN=1 python3 tools/publish.py  # same, but build only and print the cards
```

That is the whole pipeline. It scans the feeds listed in `SOURCES` at the top of `tools/publish.py`, drops anything already published, asks a model to pick up to `PER_RUN` distinct stories, fetches each article, writes a Malayalam brief, validates it, appends the cards to the current week's file, rebuilds `index.html` and the archive pages, and pushes one commit. It runs from GitHub Actions (`.github/workflows/publish.yml`); the same command works from a laptop with the model keys exported.

## Keys it needs

- `GEMINI_API_KEY`, and optionally `GEMINI_API_KEY_2` / `_3` for extra daily allowance. Writes with `MODEL_NAME` (default `gemini-4-hydrogen`).
- `MODEL_API_KEY`: Groq. Used for the picker and as the overflow writer.
- `PICK_MODEL` (default `gemini-3.5-flash-lite`): the cheap model that picks stories.
- `WRITER=groq` reverses the writer order so Groq writes first, for a night when the Gemini daily allowance is spent.

Free-tier ceilings, measured 13 Dec 2026: Gemini 4 Hydrogen is 5 requests a minute and **20 a day per project**; Gemini 3.5 Flash Lite is 500 a day; Groq gpt-oss-120b is 8,000 tokens a minute and **200,000 tokens a day**, which is about nine batches of two briefs. Gemini's daily counter resets at midnight Pacific, which is 13:30 IST.

## Sources

`SOURCES` in `tools/publish.py`. Working today: Mathrubhumi, Suprabhaatham, Madhyamam, Chandrika, MediaOne, Reporter TV, The Hindu Kerala, ToI, Indian Express, HT, NDTV, India Today, ABP, BBC, CNN, Aaj Tak, Amar Ujala, Bhaskar, Daily Thanthi, Vijaya Karnataka, plus the government release page `pressrelease.kerala.gov.in/statewide`. Blocked or unusable and deliberately skipped: Zee, Asianet/News18, Lokmat, Big TV, 24 News, Republic, Kairali, Keralavision, Eenadu. Never work around a block with a fake browser identity.

## The card format

Each entry in a week file (`data/cards-YYYY-MM-Www.json`) is one card:

```
{
 "id": "mathrubhumi-2026-12-13-b7fa2e",
 "cat": "kerala",                       // kerala | india | world | business | sports | tech
 "chip": "കേരളം",                        // the label the page shows for that category
 "title": "...", "standfirst": "...",
 "date": "ഡിസംബർ 13, 2026",
 "meta": "മാധ്യമ റിപ്പോർട്ട് അടിസ്ഥാനമാക്കിയുള്ള സ്വന്തം രചന",
 "story": ["paragraph one", "paragraph two"],
 "credit": {"label": "ഉറവിടം:", "name": "Mathrubhumi", "url": "https://..."},
 "published": "2026-12-13T18:10:00+05:30",
 "keys": ["..."],                       // dedupe keywords
 "writer": "groq:openai/gpt-oss-120b"   // which model wrote it
}
```

## Credit lines, never mixed

- Outlet card: `ഉറവിടം: <outlet>` linking the article, and meta `മാധ്യമ റിപ്പോർട്ട് അടിസ്ഥാനമാക്കിയുള്ള സ്വന്തം രചന`.
- Government release card: `ഉറവിടം: Information & Public Relations Department, Government of Kerala`, and meta `സർക്കാർ വാർത്താക്കുറിപ്പ് അടിസ്ഥാനമാക്കിയുള്ള റിപ്പോർട്ട്`.
- Never mix the two on one card. Never use an outlet's photograph. Illustrations go in `img/` with a credit, badge `ഇലസ്ട്രേഷൻ` for the actual subject or `പ്രതീകാത്മക ചിത്രം` for a class stand-in, and a caption saying it is not a photo of the event.

## What the validator refuses

`problem()` in `tools/publish.py` rejects a draft and retries once, then drops it, when:

- the category is not one of the six, or the title or standfirst length is out of range;
- the body is not 2 to 6 paragraphs of at least 120 characters each;
- no keywords are given;
- an eight-word phrase from the article appears in the brief (copying);
- the Malayalam body carries Latin-script words that are not in `LATIN_OK` (proper nouns, brands, units). The rejection names the words; add real names to the list rather than loosening the gate.

Other rules that are not code: verify every figure, date and name against the article; a date the source does not print is left out; sensitive stories get no image that could read as the person or the place; a category with nothing fresh stays empty and silent.

## Dedupe, and its known gap

Dedupe is at the level of the event. The pipeline drops a candidate whose URL is already published, or whose title is 0.5-similar to a published title. **That similarity test is weak across outlets:** on 13 December the same boat accident arrived from Reporter TV and Mathrubhumi with different headlines and both got through. Check the top of the current week's file before publishing a breaking story that another outlet may already have covered.

## Traps worth knowing

- Never delete or rename `index.html`; a delete-and-rename leaves a 404 window, and the GitHub upload page silently renames files.
- The GitHub web editor caps a single commit at about 262,145 bytes, which is why images live in `img/` rather than inline.
- `index.html` keeps the newest 20 cards and moves older ones to `archive-YYYY-MM-Www.html`; it is built by `build()` in `tools/publish.py`, so do not hand-edit the shell.
- Commits made by the pipeline are authored `nelli-updates-bot <bot@nelliupdates.denelli.in>`. Commits made in the GitHub web editor show as the owner's account, which is expected.
- GitHub's `schedule` trigger did not fire once on this repo on 13 December; every automated run that night was started by hand with `workflow_dispatch`. Treat the cron as best-effort.
