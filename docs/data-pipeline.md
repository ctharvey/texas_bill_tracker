# Data pipeline

Everything the site shows is built on the VPS by systemd jobs that write under
`/var/www/html/texas-bill-atlas/live/`, served at `/live/`. The site loads `live/bills-app.json` first, then
`live/bills.json`, then the bundled `data/bills.json` (both live files accepted only as official-FTP snapshots of at
least 1,000 bills; a timeout on `bills-app.json` goes straight to the bundled copy).

| Unit | Schedule | Runs | Writes |
|---|---|---|---|
| `texas-bill-data` | hourly at :17 | `sync_ftp.py`, then `build_feeds.py`, then a Cloudflare purge | most of `live/` (below) |
| `texas-bill-review` | 2 min after the last run, :35 backstop | `review_pipeline.py` | `live/luna/` (see [review-pipeline.md](review-pipeline.md)) |
| `texas-bill-captions` | hourly at :25 | `fetch_captions.py` | private `/var/lib/texas-bill-captions/` (nothing in `live/`) |
| `texas-bill-og` | hourly at :40 | `build_og.mjs` in a network-less container | `live/og/<ID>.png`, `rendered.json` |
| `texas-bill-agent` | hourly at :50 | `build_agent.mjs` in a network-less container | `live/agent/` (agent.billatlas.org) |
| `texas-bill-members` | daily at 09:47 | `sync_members.py` | `live/members.json` |
| `texas-bill-law` | weekly, Sunday 08:23 | `sync_law.py` | `live/law/` (current law) |

Each unit takes the whole `scripts/` folder from one `main` commit of the deployer's repository, so code can move
between files without reinstalling units. A push that changes a job's code or inputs reruns that job (see
[deployment.md](deployment.md)). Failures start `texas-bill-alert@<unit>`.

## Data run (`texas-bill-data`)

`sync_ftp.py` reads TLC's bulk FTP (`/bills/90r/billhistory` and the text folders):

- **Snapshot**: `live/bills.json`, replaced atomically only when at least a third of the files read parse. When
  nothing changed it keeps `generated_at` until it is six hours old, then writes a heartbeat; an eight-hour-old
  snapshot therefore means the job has stopped. Right after it, the same snapshot is written compact as
  `live/bills-app.json` (see [data-model.md](data-model.md#bill-snapshot-livebillsjson-bundled-databillsjson)). The old
  `bills-app.json` is deleted before `bills.json` is replaced, so a run killed between the two writes never leaves an
  older copy for the app to prefer; a failed write deletes any old file and is listed in the run's failures, while the
  app falls back to `bills.json`.
- **Run status**: every run that publishes a snapshot writes `live/sync-status.json` (`checked_at`, the snapshot's
  `generated_at`, transfer errors, reconnects, the run's failures). `daily_check.py` judges the job by `checked_at`
  (one missed hourly run passes, two fail), so a quiet Legislature no longer reads as stale. It is outside the purged
  paths, so rewriting it every hour purges nothing.
- **Connection errors**: TLC's server sometimes answers out of step (`200 Type set to I.`) or drops the connection.
  The listing, or the one file, is read again on a new connection, at most 3 times per run; `error_perm` (550) is
  about the file and is not retried.
- **Incremental reads**: it LISTs each folder and reads only new or changed history files, plus 1/24 of the rest as
  a daily re-check, at most `--max-histories` (3000) or `--history-minutes` (20) per run. `--full` reads everything.
  Fingerprints are in `live/ftp-history-state.json`.
- **History**: `live/history/<BILL>/history.json` (last 400 coded actions, document links), analyses and fiscal
  notes as Markdown with `documents.json` (at most `--max-docs` 200 downloads per run), and committee witness lists
  (`witnesses-<H|S>.json`) once a bill has a hearing.
- **Bill text**: each version's official HTML as Markdown in `live/text/<BILL>/<code>.md` with `index.json`
  (`<ins>`/`<del>` for changes, one paragraph per line), at most `--max-texts` (400) per run. Each version records the
  SHA-256 of the official file (`source_sha256`) and of our copy (`sha256`). Texts TLC has not posted yet are
  remembered in `live/ftp-text-pending.json`.

- **Schedule**: after the documents stage, the hourly data run reads the Legislature's four public RSS feeds (upcoming
  committee meetings and floor calendars, House and Senate) once each, one second apart: four small requests an hour.
  Meeting notices and calendars under `/tlodocs/` are linked, never fetched, because the site's robots.txt disallows
  that path. It joins them with the scheduled hearings, formal meetings and floor calendar placements in the bills'
  own FTP histories, by chamber, day and committee (a subcommittee first, else its committee), and writes
  `live/today.json` (Chicago days, yesterday on). A feed that fails keeps its last good rows and is marked stale
  (`stale_since`); the pages then say the official feed is not answering. An hour's failure is only logged; a feed
  down for a day is reported as a failed stage, which fails the unit and alerts. The bill part is always rebuilt. If
  the stored histories could not be loaded the stage is skipped and reported, and the last file stays. The stage runs
  only when `--out` is in a folder named live, or with `--today PATH`. `live/hearings/90R.json` is a permanent log of
  every committee meeting ever listed, by its official notice id (like `89R-C4102025030608001`), with `first_seen`
  and `withdrawn` (true when a later meeting leaves its feed), so recordings and transcripts can be attached later;
  an unreadable log is never overwritten. `today.json` is not in the Cloudflare purge list, so the normal short cache
  applies. On the site, Today shows "Hearings and committee meetings" by day and "Floor calendars", and Home's
  Upcoming hearings card lists dated hearings with starred and followed bills first; a starred or followed bill newly
  scheduled for a hearing now counts as changed in the Your bills card. Without the file both pages work as before.

- **Recordings**: just before the schedule, `sync_recordings` reads the Senate's public archive page
  (`https://senate.texas.gov/av-archive.php`, the current session's list) once, and only when the hearing log has a
  Senate meeting from the last 14 days. It matches recordings to logged meetings by date and committee and stores the
  video ids in the log (`videos`). Floor sessions, press conferences and joint hearings are ignored. A recording with no
  listed meeting is not linked. One whose committee has two notices that day goes on both, marked `shared`. The run
  prints both kinds. An archive page with no recordings is fine until one has been matched, then it is a failed read. The data
  run fetches no video, audio or player page. A failed read keeps the stored links; a day of failures is reported as a failed stage. The
  schedule then writes the last seven days' hearings with recordings to `today.json` as `recent`, which Today shows
  as "Recent Senate hearings". House hearings have no links yet. A recording whose transcript page is published gets a
  "Transcript" link beside its Watch or Listen link. Captions are collected by the separate captions job
  ([below](#senate-captions-texas-bill-captions)).

- **Transcripts** (`scripts/atlas/sync/transcripts.py`): right after the recordings stage and before the schedule, the
  run publishes the finished transcripts the captions job keeps under `--captions-dir` (default
  `/var/lib/texas-bill-captions`) as `live/transcripts/<vid>.json` and `live/transcripts/index.json` (shapes in
  [data-model.md](data-model.md#other-live-files)). Only recordings attached to a Senate meeting in the hearing log
  are published; one with no finished `transcript.json` is skipped. Caption cues become paragraphs, and a page is
  rewritten only when its content changes. What stays and what goes: an existing page is kept when its private
  transcript is missing, incomplete or invalid (the run prints the recording and the reason, counts it as `invalid`
  and adds a `transcripts: N invalid` failure line, while the page already published stays up); a page whose recording
  has left the hearing log is deleted; and the index lists only pages whose file is still in the published shape. The
  launch switch is `PUBLIC = False` at the top of the module: while it is off the stage deletes
  `live/transcripts/index.json` first, then every `<vid>.json` page, and nothing is published, so the hourly run keeps
  the folder empty after the first. With the switch on, an unreadable hearing log or captions folder changes
  nothing: the stage reports as a failed line and leaves the published files as they were. No transcript failure stops
  the snapshot or the later schedule stage; the stage never fails the snapshot. The vids it publishes are handed to
  the schedule, which marks those videos `transcript: true` in `today.json` (see above), so Today links to the pages.

`build_feeds.py` then builds from the snapshot, Luna's tags and the roster:

- RSS feeds: `live/feeds/<ID>.xml` per bill, `live/feeds/members/<CODE>.xml` per legislator and
  `live/feeds/law/<CODE>-<section>.xml` per law section a bill changes (every action on those bills, newest 200 items,
  with the matching limits and the official link, plus a "Now amends/adds/repeals" item dated the run that first
  indexed the bill on the section, from `live/statutes/first-seen.json`). A law feed whose section no bill changes any more is rewritten
  empty, never removed, so a followed link keeps working.
- Share pages `live/share/<ID>.html`, served at `/bill/<ID>` to every visitor (people are sent on to the app), with the
  official record, a `text/markdown` alternate link to the agent edition, schema.org `Legislation` data and the first 3,000 characters of text. Rewritten pages are submitted to
  IndexNow (`--no-indexnow` turns this off).
- Law pages `live/share/law/<CODE>/<section>.html`, one per section in `live/statutes/` (about 3,900), served at
  `/law/<CODE>/<section>` to everyone by the gateway: the bills that change the section, its current text from
  `live/law` (up to 3,000 characters; new sections have none) and the official link. Pages for sections no bill
  changes any more are removed. Written quietly after the statute index. A section or chapter with no page here is
  rendered on request by the sync service (`scripts/law_on_demand.py`), and a key not in `live/law` gets a 404. Those
  pages are `noindex, follow` and not in the sitemap, except sections of the search codes (`SEARCH_CODES` in
  `scripts/atlas/feeds/statutes/parse.py`: Penal, Family, Transportation and Property, #60), which are indexable and
  all listed in the laws sitemap with the code's `copied_at` day. Their chapter pages stay noindex.
- Bill-number pages (with the shell only, `scripts/atlas/feeds/ranges.py`): `live/share/bills.html` at `/bills` lists
  each bill type's ranges with their counts, and `live/share/bills/<type>/<start>.html` at `/bills/hb/1000` lists the
  bills numbered HB 1000 to 1099, lowest first (the first range of each type is `/bills/<type>/1`, numbers 1 to 99). A
  range that empties is removed. Bill pages in the shell link to their range, and their breadcrumb runs Home > Bills by
  number > the range > the bill.
- County pages (#63, `scripts/atlas/feeds/counties.py`, with the shell): `live/share/counties.html` (`/counties`) and
  `live/share/county/<slug>.html` (`/county/fort-bend`) for all 254 counties in `data/geo/districts.json` (`--districts`).
  The unit unpacks only `scripts/` and `data/census`, so on the server that file is read from the published release
  (`current/data/geo/districts.json`, beside the shell); without it the run says so and writes no county pages.
  Each lists the bills that name the county or a city in it (Luna's review places and the caption, as Near you
  matches), the bills whose own new or changed population limits list it (`live/brackets/index.json`, 40 counties or
  fewer), and the House and Senate members whose districts cover it. A county no bill names or reaches is
  `noindex, follow` and not in the sitemap. The bracket index is now built before these pages; its status line still
  prints last. `src/features/county/view.js` draws the same page in the app.
- District pages (#39, `scripts/atlas/feeds/districts.py`, with the shell): `live/share/districts.html` (`/districts`) and
  `live/share/district/<chamber>/<n>.html` (`/district/house/6`) for all 150 House and 31 Senate districts. Each names
  the district's member from the roster, the counties it covers (`data/geo/districts.json`) and up to 50 of the member's
  bills, newest action first. A district with no coded member is `noindex, follow` and not in the sitemap.
  `src/features/district/view.js` draws the same page in the app.
- Weekly pages (#65, `scripts/atlas/feeds/weeks.py`): `live/weeks/<Monday>.json` and `live/weeks/index.json`, which the
  app draws `/week/<Monday>` and the Articles page's list from, and with the shell `live/share/week/<Monday>.html`. A week
  runs Monday to Sunday, Texas time, and is written only when a bill was filed or moved in it. Filing entries, author and
  sponsor authorizations and journal notes are not moves. Every week is worked out again each run from the snapshot's
  dated actions (a bill with 12, the most the snapshot keeps, from its `history.json`), so official corrections reach past weeks.
  `src/features/week/view.js` draws the page in the app.
- Article pages (#53, `scripts/atlas/feeds/articles.py`, with the shell): `live/share/articles.html` and
  `live/share/articles/<slug>.html` from the `articles` list in the agent build's `data/pages.json`, whose bodies the app's
  own renderer drew. A new article shows here after the next agent build and the data run that follows it.
- Issue guide pages (`scripts/atlas/feeds/guides.py`, with the shell): `live/share/guide/<slug>.html` (`/guide/data-centers`)
  from the agent build's `guides` list in `data/pages.json`, whose bodies the app's `guideMarkup()` draws, and listed in the
  groups sitemap; bill pages and topic pages link to them, and a guide no longer listed loses its page. The list is `GUIDES`
  in `src/guides/index.js`, edited by hand: a new guide is a new entry, whose shape `tests/guides.test.mjs` checks. To add a
  bill, put it in a group entry, or under `excluded` with a reason, and update `reviewed` after checking the text. The agent
  build warns about bills that carry the guide's subject but are neither listed nor excluded (it never adds them), and about
  guides with problems, which it leaves out.
- `live/sitemap.xml`, a sitemap index of `live/sitemaps/{bills,laws,members,groups,pages}.xml` (only non-empty children are written;
  laws list sections and chapters, groups list topics, agencies, bill-number pages and guides, pages list home, today, priority-bills, agencies and about). Each entry's `lastmod` comes from
  data: the last action or Luna review (bills), first-seen days or the law copy's `copied_at` (laws), the newest bill (members, groups
  and bill-number pages by their own bills, home, today); the index's `lastmod` is the newest in its child. The API docs from `scripts/api/` (`api-catalog.json`, `openapi.json`, `auth.md`).
- Status badges `live/badge/<ID>.svg` (`scripts/atlas/feeds/badges.py`, written quietly after the share pages): a
  20px two-part SVG, the bill number and the type of its most recent action (the label the bill page shows, from
  `LAST_ACTION_TYPES` in `src/taxonomy.js`; both copies are checked against `tests/fixtures/last_actions.json`). No
  script, link or external reference. Badges for bills no longer in the snapshot are removed. They are not in the
  edge's 30-day prefixes, so they follow the 5-minute `/live/*` cache and need no purge. Bill pages (static and app)
  show an "Embed or cite this bill" box with HTML, Markdown and citation snippets that use the badge.
- Share-card inputs `live/og/cards.json`, and bill art `live/og/art/<ID>.jpg` with `art.json`.
- Statutes: `live/statutes/` lists the law sections each bill amends, adds or repeals, with the quoted wording.
- Population limits: `live/brackets/` lists each population test and the places that meet it under the 2020 Census
  (`data/census/tx_population_2020.json`, from `scripts/census_places.py`; skipped if absent).

The edge keeps the files only this run writes (`bills.json`, `bills-app.json`, `feeds/`, `share/`, `sitemap.xml`,
`sitemaps/`, `statutes/`, `brackets/`, `text/`, `history/`, the API docs) for 30 days, so after every run, finished or
not, `purge_cache.py` purges the ones that changed. It compares each file's modification time and size with
`live/purge-state.json`, the fingerprint from the last successful purge, and purges added, rewritten and deleted files
by exact path (a folder with too many changes goes whole; at most 100 paths per request). A typical run purges a few
dozen paths; a run that changed nothing sends no request. A failed purge keeps the old fingerprint, so the next run
purges both runs' changes,
and sets `pending_since`; `daily_check.py` warns while a purge is pending and fails after 2 hours. Without a usable
state file it purges every prefix.

## Senate captions (`texas-bill-captions`)

`fetch_captions.py` (`atlas/sync/captions.py`) reads the recordings matched in the hearing log, newest first, and
collects the Senate's own English captions for each. It reads the player page on senate.texas.gov, then the caption
list and caption files on the Senate's video host. It never fetches video or audio, and publishes nothing.

- **Pace**: one request a second, at most 50 minutes a run. A two to seven hour hearing is about 1,200 to 4,000 small
  files, so a long one takes more than one run; files already fetched are kept. A list of more than 12,000 files (about
  20 hours) is not accepted.
- **Order**: recordings that are not failing come first, newest first; then failing ones, longest unchecked first. So
  one recording's trouble does not keep the others from being tried.
- **Complete or nothing**: `transcript.json` is written only after the finished caption list and every file on it have
  been read and joined. Phrases the Senate splits across two files are joined again. A list that has not ended, or
  that changes while it is read, is checked again in 3 hours.
- **Rechecks**: a finished recording is checked daily for 14 days. If the caption list changed, it is collected again
  and replaces the old transcript only when complete. New captions that are empty, or have less than 80% of the old
  text, are archived but do not replace it ("kept"). Archives are never deleted. A file replaced under the same name
  with the list unchanged is not noticed.
- **No captions**: a recording without captions is checked daily until it has had none for 7 days.
- **Refusals**: a 429, or a 403 that is not the video host's "no such file" reply, stops all requests for 24 hours
  (`run.json`) and alerts. The recording that was refused waits 48 hours, so the next run starts with another one. The
  video host answers 403 with `<Code>AccessDenied</Code>` for a file that does not exist; that is an ordinary failure
  of the one recording.
- **Failures**: a failed recording is tried again after 6, 12, 24, then every 48 hours; one with a missing caption file
  after 24 hours. It is given up only after at least 5 failures in a row over at least 14 days; fetching any new file
  starts the count again. Three failed recordings in a row stop the run, not counting ones whose captions are not
  there yet.
- **Alerts**: the job exits 1, which alerts, at most once in 24 hours for a run stopped by failures, a recording that
  failed 4 times in a row, was given up or kept its older transcript, or an unexpected error. News in between waits in
  `alerts.json` for the next alert, except a stopped run, which is only in the log. A new refusal always alerts. A
  problem on the server itself (an unwritable folder, an unreadable hearing log) exits 1 every run.

To collect one recording by hand, on the server and as the service account so the job can still write the files:
`sudo -u texas-bill-atlas python3 scripts/fetch_captions.py --out /var/lib/texas-bill-captions --vid <id>`, from the
code of the deployed commit. This ignores the waiting times, including for a recording that was given up, but not a
24-hour block. A push that changes this job's code does not start it; the next hourly run uses the new code.

## Other jobs

- **Members**: `sync_members.py` joins the TLO roster (member code and the display name bill histories use) to the
  Legislative Reference Library for party, district and service. Authors match by exact chamber and display name.
  Members-elect without an LRL record take party and district from `data/members_elect_2026.json`; delete it once
  LRL lists the 90th Legislature.
- **Current law**: `sync_law.py` copies the Texas Constitution and every code from the Legislative Council's own
  per-code downloads (zipped HTML listed in statutes.capitol.texas.gov's `assets/StatuteCodeDownloads.json`, served
  from tcss.legis.texas.gov; about 42 MB for all 31). Each chapter becomes `live/law/<CODE>/<chapter>.md` (wording
  unchanged, one `## Sec.` or `## Art.` line per section); `live/law/<CODE>/index.json` lists each chapter's file,
  SHA-256 and section headings, and `live/law/index.json` the codes, their zip's ETag, Last-Modified and SHA-256, and
  chapter headings. One file per chapter keeps it to about 5,000 files and 140 MB (one per section would be 123,000
  files and over 500 MB in 4 KB blocks); no zip or HTML is kept. A refresh asks for each zip with its ETag, so only
  changed codes are downloaded, rewrites only chapters whose text changed and deletes chapters that left a code. A code
  that suddenly loses half its chapters is refused and keeps its old copy; stray files in the official zips
  (`cr.17 - Copy.htm`) are skipped and listed. Agent bill pages show the current text of each section the bill amends
  or repeals (from `live/statutes/`), inlined up to 4,000 characters.
- **Share cards**: `build_og.mjs` (layout in `og_card.mjs`) draws a 1200x630 card per bill with satori and resvg,
  only where `cards.json` shows a new version. A bill with art in `scripts/og_art/<ID>.jpg` gets a poster card. npm
  packages are installed on the VPS once per lockfile with `sudo sh scripts/install_og_deps.sh`; the unit refuses to
  run without them.
- **Agent edition**: `build_agent.mjs` reuses the site's own code under `src/` (including the home, Today and Priority bills views,
  which it pre-renders into `data/pages.json`; the data job writes those into the site's static `/`, `/today` and
  `/priority-bills` pages, so any `src/` change reruns agent after a deploy and `refresh_jobs.sh` then runs data once more)
  to write a Markdown and JSON page per bill, index pages per filter, district pages, `llms.txt`, `robots.txt`,
  `sitemap.xml` and `index.html`. Search (`agent.billatlas.org/search`) is served by the sync service
  (`scripts/atlas/search.py`).

## Site flags

`live/site-flags.json` holds operator switches the page reads on every load. Today: `"bill_art_banner": true` shows
the art banner on bill pages; a missing or unreadable file means off.

```sh
echo '{"bill_art_banner": true}' | sudo -u texas-bill-atlas tee /var/www/html/texas-bill-atlas/live/site-flags.json
```

## District maps

`data/geo/` is built on a desktop, never on the server: download the TLC plan shapefiles (`planh2316.zip`,
`plans2168.zip`), reports `h_r150.xls`, `s_r150.xls`, `h_r125.xls`, `s_r125.xls` (data.capitol.texas.gov) and
`cb_2024_us_county_500k.zip` (census.gov) into one folder, then run
`python scripts/build_districts.py --inputs <folder>` (needs `xlrd==2.0.1` and mapshaper via `npx`). The build checks
150 House and 31 Senate districts and 254 counties, or stops.
