# Data model

## Bill snapshot (`live/bills.json`, bundled `data/bills.json`)

Top level: `session` ("90R"), `generated_at`, `data_mode` (`official-ftp`; the site and the deployer refuse anything
else), `coverage_note`, `sources`, `author_profiles` (curated leadership and committee facts).

`live/bills-app.json` is the app's smaller copy of the same snapshot: written beside `live/bills.json` right after it
is replaced, compact JSON, same top-level fields and bills in the same order. Per bill it leaves out `source_path`,
`source_record` and `source_updated`, `caption` when it repeats `title`, and `html` in `text_versions` entries whose
link is not https. Empty `coauthors`, `sponsors`, `cosponsors` and `subjects` stay (a missing key means "not reported"
there). `live/bills.json` is unchanged and remains the documented public file.

Each bill (`bills[]`):

| Field | Meaning |
|---|---|
| `id`, `number`, `chamber`, `title`, `caption` | Identity and official caption |
| `status`, `filed_at`, `last_action`, `last_action_date`, `actions`, `action_dates` | Official history; `last_action` is TLO's `MM/DD/YYYY H\|S\|E text`. `actions` keeps only the last 12; `status` (Filed, Referred, Scheduled, Heard, Advanced, Passed, Enacted, Vetoed) comes from the full history |
| `hearing` | `heard`, `scheduled` or `none`, from the full history. The site falls back to `actions` when it is missing |
| `stage_files` | Which gated bill-page stage files can exist yet, from the full history: `fiscal` (a fiscal note or analysis is listed, so `luna/fiscal/<BILL>.json` may follow), `witnesses-H` / `witnesses-S` (that chamber's hearing codes, the rule `sync_witnesses` writes by). A precondition, not a promise. The bill page skips fetching the others; a record without the field fetches all of them. `luna/changes` is not gated here (a revised text of the same version also gets one): the page asks for it only when Luna's tags entry says `changes: true` |
| `committees`, `committee` | Each referral `{chamber, name, status, votes?, subcommittee?, subcommittee_status?}` from TLC's committee attributes (`votes` once the committee has voted); `committee` is the one now holding the bill, else the last |
| `author`, `authors`, `coauthors`, `sponsors`, `cosponsors` | Members by role; authors and coauthors are from the originating chamber, sponsors from the other. `author` is a display string kept for compatibility |
| `subjects` | TLC subject index, index codes removed |
| `companions` | `{id, author, relation}` from the history ("SB 132 by Menendez, Identical") |
| `text_versions` | Official text versions and their links |
| `source_path`, `source_record`, `source_updated` | Which FTP file the record came from and when TLC last changed it |
| `topics`, `agencies`, `impacts`, `constituencies`, `source_verified` | Hand-reviewed tags, present on a few bills only; they survive refreshes |

Topics, agencies and the rest for other bills come from caption rules in `src/taxonomy.js` (the policy areas and agency register themselves are in `src/taxonomy_lists.js`, which the Python extraction reads too) or from Luna's published
review (`live/luna/tags.json`), never from the snapshot itself.

CSV import accepts columns such as `id`, `title`, `caption`, `author`, `status`, `filed_at`, `topics` and `agencies`
(multi-value columns separated by `|`). Imports stay in memory.

## Other `live/` files

| Path | Format | Written by |
|---|---|---|
| `bills-app.json` | Compact app copy of `bills.json` (above); the app loads it before `bills.json` | data run |
| `members.json` | `texas-bill-members-v1`: `members` keyed `<chamber>\|<TLO display name>`, plus additive `aliases` (`<chamber>\|<surname>, <suffix>` -> member key, e.g. `house\|Ochoa, Jr.` -> `house\|Ochoa`) for members whose full name ends in Jr./Sr./II/III/IV, because bills list those as "Ochoa, Jr." while TLO's display name is "Ochoa". Lookups try the exact key, then `aliases`; a file without `aliases` behaves as before | members job |
| `history/<BILL>/history.json`, `documents.json`, `witnesses-<H\|S>.json` | `texas-bill-history-v1`, `-documents-v1`, `-witnesses-v1` | data run |
| `today.json` | `texas-bill-today-v1`: `generated_at`, `sources` per feed (`checked_at`, `stale_since`), `feeds` (`meetings`, `calendars`), `hearings` (groups: `chamber`, `date`, `committee`, `meetings` `[{id, code, time, time_note, room, notice_url}]`, `bills` `[{id, kind, posted}]`), `placements` `[{bill, chamber, date, calendar}]`, `recent` (finished Senate hearings of the last seven days: `chamber`, `date`, `committee`, `videos` `[{vid, part, audio_only, transcript?}]`, with `shared` as in the log and `transcript: true` on a recording with a published `live/transcripts/<vid>.json` so Today links to its transcript, `bills` `[{id, kind}]`; absent in older files) | data run |
| `hearings/90R.json` | `texas-bill-hearing-log-v1`: `meetings` keyed by the official notice id (like `89R-C4102025030608001`), each `{id, chamber, committee, code, date, time, time_note, room, notice_url, first_seen, withdrawn}`, plus `videos` `[{vid, part, audio_only}]` once a Senate recording is matched (`vid` is the number in `videoplayer.php?vid=`; `shared: true` when the committee has more than one notice that day, so the recording may belong to another of them); `recordings_failing_since` is present only while the Senate archive cannot be read; `withdrawn` is true when a later meeting leaves its feed. An unreadable log is never overwritten | data run |
| `text/<BILL>/<code>.md`, `index.json` | Markdown, one paragraph per line, `### SECTION n.` headings, `<ins>`/`<del>` | data run |
| `weeks/<Monday>.json`, `weeks/index.json` | `texas-bill-week-v1`: `week`, `end`, `open`, `previous`, `next`, counts, `filed` `[[topic, [bill id]]]`, `moved` `[[topic, [[bill id, action, day]]]]`; `texas-bill-weeks-v1`: `weeks` `[[Monday, Sunday, filed, moved]]`, newest first | data run |
| `transcripts/<vid>.json` | `texas-bill-transcript-v1`: `format`, `vid` (the Senate recording number in `videoplayer.php?vid=`), `meetings` `[{date, committee}]` (every logged Senate meeting the recording is attached to, oldest first), `part` (a positive integer when the recording is one part, else null), `audio_only`, `timing` (`exact` or `file`: how the caption times line up with the video), `duration_ms`, `collected_at`, `paragraphs` `[{t, new, text}]` (`t` is the paragraph's start in milliseconds of video time; `new` is true where a speaker begins); additive keys `bills` `[{id, kind, date, committee, first}]`, in bill order, the bills posted for the hearing on the meeting(s) of that recording (`kind` is `hearing` or `meeting`; `date` and `committee` are that meeting; `first` is the ms time of the first paragraph mentioning the bill, or null; the committee used for matching is the one the bill was referred to on the hearing day), and `mentions` `[[paragraph index, start, end, bill id]]`, ascending and non-overlapping, half-open offsets in UTF-16 code units into the paragraph text, only bills in `bills`; both omitted when empty. One page per recording with a finished transcript; written only while the launch switch in `scripts/atlas/sync/transcripts.py` is on | data run |
| `transcripts/index.json` | `texas-bill-transcripts-v1`: `transcripts` `[{vid, meetings, part, audio_only, duration_ms}]`, newest meeting day first, then committee, part and vid; only pages whose file is still in the published shape are listed, and the list is empty when nothing is published. Written only while the launch switch is on | data run |
| `transcripts/bills.json` | `texas-bill-transcript-bills-v1`: `format` and `bills` `{<bill id>: [{vid, date, committee, part, audio_only, timing, first}]}`, one row per bill and recording, newest date first then committee, part and vid, built from the published page files. Written only while the launch switch is on; a run with the switch on but no bill input keeps the links on unchanged pages and only rebuilds an existing file, and switching it off removes the file | data run |
| `statutes/index.json`, `statutes/sections/` | `texas-bill-statutes-v1` (kinds: `m` amends, `n` adds, `r` repeals; `sections[key].h` = the section's heading: as current law reads when any bill amends or repeals it, else only when every adding bill gives the same one; `sections[key].hb` = `{bill: heading}` for adding bills whose own heading differs; `sections[key].f` = `{bill: day}` for pairs first seen after `first_seen_from`, copied from `first-seen.json`) | data run |
| `statutes/first-seen.json` | `texas-bill-statutes-first-seen-v1`: `{from, pairs: {key: {bill: day or null}}}`, the Chicago day of the data run that first indexed each pair (null: already indexed at the `from` baseline). Only grows: a pair that leaves keeps its day; an unreadable file is left alone and stops new stamps rather than restarting | data run |
| `statutes/index.json` `chapters` | Additive key of `texas-bill-statutes-v1`: `{"PE 46": {h, b: [[bill, "r"\|"m"\|"n"]], f?}}` for whole-chapter changes only (a chapter repealed, amended as a part, or added; chapters a bill merely cites are left out; only the 27 codes, chapter id uppercase, key `^[A-Z]{2} \d+[A-Z]?$`). `h` = the chapter heading from the law copy without "CHAPTER 46. " and the trailing period, or "" when unknown. `b` sorts like a section's, `f` = `{bill: day}` as for sections. Section-level bills in a chapter are not copied here: derive them from `sections` (chapter = the number before the first dot). Chapter pairs live in `first-seen.json` under their dotless key; `chapters_from` there is the day chapters began to be recorded (earlier chapter pairs are null, so deploying does not flood). A run that finds no chapters leaves their history alone | data run |
| `feeds/law/<CODE>-<section>.xml`, `feeds/law/<CODE>-<chapter>.xml` | RSS. A chapter feed (e.g. `PE-46.xml`, title "Penal Code chapter 46 (Weapons)") combines the chapter's whole-chapter bills and every section-level bill in it, with "Now amends § 46.06" / "Now repeals the whole chapter" items from the first-seen days. Like section feeds, rewritten empty (never removed) when the chapter loses its bills | data run |
| `share/law/<CODE>/<section>.html`, `share/law/<CODE>/<chapter>.html` | Law share pages. A chapter page (`PE/46.html`) is titled "Penal Code Chapter 46: Weapons", lists the whole-chapter bills and the sections bills change, and uses `https://billatlas.org/#chapter?law=PE&ch=46` as canonical and app link. Chapter pages are not in the sitemap (the gateway serves `/law/<CODE>/<section>` only). Stale chapter pages are removed without touching section pages in the same folder | data run |
| `law/<CODE>/<chapter>.md`, `law/<CODE>/index.json`, `law/index.json` | `texas-bill-law-v1`, the current-law copy | law job |
| `law/search/<prefix>.json`, `law/search/index.json` | `texas-bill-law-search-v1`: `<prefix>.json` is a compact JSON list of `[key, heading]` (`["PE 46.02", "UNLAWFUL CARRYING WEAPONS"]`, `["PE 46", "WEAPONS"]`, official uppercase; the client title-cases) for every section and chapter of the 27 tracked codes. A prefix is the first 3 characters of a lowercased `[a-z0-9]+` word of 3 or more characters, not in the stop list (of and the for to in by or a an on with under from as at certain other); an entry is in each distinct prefix file once, entries sorted. `index.json` = `{format, generated_at, prefixes: {prefix: count}}`. Written only when changed, shards whose prefix vanished are removed. Rebuilt at the end of every law job and alone by `sync_law.py --out live/law --search-only` (no download) | law job |
| `brackets/index.json` | `texas-bill-brackets-v1` | data run |
| `feeds/`, `share/`, `sitemap.xml`, `og/cards.json` | RSS, HTML, sitemap, card inputs | data run |
| `luna/tags.json`, `luna/highlights/<BILL>.json`, `luna/status.json` | `texas-bill-luna-tags-v1`, `-highlights-v1`, `-status-v1`. A tags entry has `changes: true` when its review is a version update, the one case that publishes `luna/changes/<BILL>.json`; the bill page asks for that file only then (before Luna's data loads it waits; with Luna's data unavailable it asks, as before) | review worker |
| `og/<ID>.png`, `og/rendered.json` | share card images | og job |
| `agent/` | agent edition | agent job |
| `site-flags.json` | operator switches | by hand |

Highlight positions use a plain projection of each paragraph (heading marker, `<ins>`/`<del>` tags and escapes
removed; offsets in code points; paragraph 0 is the title). The same projection is computed in `sync_ftp.py`,
`review_pipeline.py` and `src/review.js`; keep them in step.

## Private caption files (`/var/lib/texas-bill-captions/`)

Written by the captions job, never served. `<vid>` is the Senate recording number.

| Path | Format |
|---|---|
| `<vid>/transcript.json` | `texas-bill-captions-v1`: `vid`, `source` (id of the caption list it was built from), `master`, `originals`, `collected_at`, `files`, `duration_ms`, `timing`, `offset_ms`, `cues` `[{t, end, text}]` in milliseconds of video time. Its presence is the only proof that a transcript is complete |
| `<vid>/captions-<source>.tar.gz` | The caption list and files exactly as received; one per version collected, never deleted. If the same list later has different files, the earlier archive is kept as `captions-<source>-<hash>.tar.gz` |
| `<vid>/parts-<source>/` | Files fetched so far for an unfinished collection |
| `<vid>/state.json` | Last result (`status`, `note`, `have`, `files`, `first_checked`, `checked_at`) and `next_check` (null: no more checks). `failures` in a row and `failing_since`; `uncaptioned_since`, when it was first seen without captions; `replacing`, true while a changed caption list is being collected; `rejected`, the id of a list that was empty or too short to replace the transcript |
| `run.json`, `lock` | The 24-hour block, when there is one; the one-run-at-a-time lock |
| `alerts.json` | `last_alert` and the `pending` notices for the next one |

## What the browser keeps

Saved data lives in `localStorage` (`src/core/storage.js`) and leaves the browser only through a sync link the
person creates. The optional Near you address lookup sends the typed address to the US Census geocoder.

- Watchlist `tx-bill-atlas-watch-90r`, followed legislators `tx-bill-atlas-follow-90r` (at most 200), saved searches
  `tx-bill-atlas-searches-90r` (at most 20), preferences and last filters `tx-bill-atlas-prefs-v1`. A followed law
  section is a saved search whose only filter is the section key as the query (`{query: "PE 46.06"}`); a query that
  is exactly a key of one of the 27 indexed codes matches only the bills the statute index lists for that section,
  never free text (so "PM 2.5" stays a text search). This holds with other filters too: `{query: "PE 46.06",
  topic: "Guns"}` is that section's bills narrowed by topic, and its summary reads "Bills that change ...". The key
  is case-sensitive: "pe 46.06" is an ordinary search that also finds the section's bills. Any saved search whose
  query is exactly a key counts a bill as new when it has a dated action after the day it was last opened, or when
  the index's first-seen day for that bill and section is on or after it. Only the search with the key alone is the
  follow: Unfollowing removes every such search for the key (a narrowed one stays, as a saved search); an import
  skips a law already followed.
- Near you `texas-bill-atlas-near-you-v1`: district numbers, county and how they were found. Coordinates and
  addresses are never stored.
- Export file `texas-bill-atlas-profile-v1`: `{lists, follows, searches, theme}`. Import also reads older
  `texas-bill-atlas-watchlist-v1` files and plain lists of bill numbers.
- Addresses: every view has a path, listed in `src/core/routes.js` (`/today`, `/explorer?chamber=Senate`,
  `/about/method`, `/bill/<ID>`, `/law/<CODE>/<section>`, `/law/<CODE>/<chapter>`, `/member/<code>/<name>`); filters
  are the query string of `/explorer` and `/watchlist`. A shared list, an open bill and a view-only sync key stay in the
  fragment (`/explorer#list=HB5,SB12`), which never reaches the server. Copied links use paths too: a shared list is
  `/explorer#list=HB5,SB12`, a sync link `/watchlist#sync=<key>`. Old `#view?...` links, including share and sync links
  copied before paths, still open the same view and are rewritten to its path on arrival (in the browser: the server
  never sees a fragment); an edit key is never written back into the address. Personal and filterable views get canonical `/` and
  `noindex, follow`.

## Sync links

`scripts/sync_service.py` (client `src/sync.js`) stores `{watch, filters, follows, searches, theme}` per link in
SQLite, keyed by SHA-256 hashes of a random edit key and a derived view key; no email, name or IP. The edit key
travels only in the URL fragment and the `X-Sync-Key` header. Saves are versioned and a conflict replays the
device's unsaved changes onto the newer data. View-only links return `{watch, filters}` and serve a combined RSS at
`/api/sync/feed/<view key>.xml`.

Limits: 32 KB body, 500 bills, 200 follows, 20 saved searches, per-client rate limits (an IPv4 address or an IPv6
/64), 100,000 lists, deletion after a year unused. Operations: [deploy/sync/README.md](../deploy/sync/README.md).
