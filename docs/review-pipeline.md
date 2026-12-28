# Luna review pipeline

`scripts/review_pipeline.py` reviews each bill's full official text with Luna (OpenAI, Flex tier) and publishes
only what it can verify. It runs as `texas-bill-review.service` under its own account; results land in
`live/luna/`.

## What it does

- **Input**: the official Markdown the site serves (`live/text/<BILL>/<code>.md`, checked against `index.json`).
  Missing or mismatched text counts as a download failure and is retried after the next data run. The PDF path is
  retired.
- **First pass** (`scripts/atlas/extraction/classify_bill.py`): summary, policy tags, affected agencies (direct or inferred), locations,
  groups, major effects, each with quotes. Quotes are matched against the text; unmatched or ambiguous quotes are
  rejected, never fuzzy-matched.
- **First-pass retries**: a first pass that was cut off (`max_output_tokens`) or failed validation, or whose summary
  still has no verified quote once its questions are done, is sent again at most twice per text
  (`MAX_FIRST_PASS_RETRIES`). Each retry is a different request (12,000 more output tokens and a note to quote
  exactly), so the cache never replays the failed answer. A retry replaces the review only if it is at least as good
  (a result, then a verified summary, then more verified claims); otherwise the earlier review stays. The debt is kept
  in `queue.json` (`first_pass_retry`, bound to the text's hash) and the bill stays on the retry list until it is paid
  or the cap is reached. A version update that was cut off or failed validation is retried the same way (32,000,
  then 44,000 and 56,000 tokens); companion reuses are not. A failed redo owes nothing while a finished review of the
  same text stands.
- **Answered stays answered** (#17): a finished review of the text now served stands until that text changes, whatever
  changes in the prompt, policy areas, schema, agency list, definitions or answer limits. A revisit replays the exact
  saved request (`<cache>/requests/<key>.json`) and its cached answer, so it is free; if either is missing the review
  is kept and the log says so. The same holds for a review's answered questions and for the headline, scope, entity
  and audit passes. New bills, new versions and changed texts always get today's request. To ask again on purpose, use
  a re-review batch (below), or `--bill-id <ID> --refresh` for one or two bills. A separate safety stop
  (`redo_stop.py`) checks every paid call just before it is sent and holds any that would only repeat finished work,
  so a mistake in these rules costs nothing: look for `SAFETY STOP` in the log or `held_redos` in `status.json`, which
  the daily check fails on. `keeps_review` in
  `scripts/atlas/review/queue.py` is the rule. Code from before this rule re-reviews every bill
  whose request has changed since, so never roll the worker back past it once the request has changed: pause the timer
  and fix forward.
- **Current law** (`--law-context`, on in production since 2026-11-19): a first pass of a text not reviewed before also gets
  the current law it changes, from `live/law` (`law_context.py`). That is the heading of every chapter the bill
  repeals, amends, adds to or names (`atlas.feeds.statutes.parse.bill_chapters`; a repealed chapter also lists its section
  headings), then the current text of each section it amends or repeals and of the sections of each repealed
  chapter, up to 2,000 characters a section and 20,000 a bill (headings are always kept). Each item has an `L_` id;
  a quote citing one is accepted only if it appears verbatim in the item's text. The items are stored with the
  review, and a revisit sends exactly those again, so a weekly law refresh never changes an answered request.
  Without the flag, and for texts already reviewed without it, every request is unchanged.
- **Agency list editions** (#25): the agency list is kept in editions, so a review can be checked against the names it
  was offered. Edition 1 is `agencies` in `src/taxonomy_lists.js`; each `agencies_added` entry
  names the edition it joined. A stored review records the edition it was made with (`agency_edition`; none means 1),
  and a revisit of the same text uses that edition again. New bills and new or revised texts get the latest edition. To rerun chosen bills against it,
  `scripts/agency_rerun_candidates.py --cache-dir <cache>` lists reviews that name an added body without an id, with
  the `--bill-id` flags; run `review_pipeline.py` with those flags and `--refresh` (paid, about a cent a bill), or list
  them in a batch.
  Every added body is matched by name at publish time whatever the edition, so the site shows it before any rerun.
  `agencies_unlisted` names ids the site does not show as agencies (the House and Senate, #33). They stay in `agencies`,
  since taking one out would change every request; `src/taxonomy.js` drops them from lists, filters and bills.
- **Follow-up questions**: up to three targeted questions per bill per run for unresolved citations or agencies,
  answered from source-generated options. Official statute chapters are fetched from fixed URLs only and cached
  privately for seven days.
- **Staged review** (`--stages`): a new text version gets a version update ("What changed",
  `live/luna/changes/<BILL>.json`); a fiscal note or analysis gets a fiscal check (`live/luna/fiscal/<BILL>.json`).
- **Second pass** (`--suggest-topics`): an "In brief" headline and search terms (`extras.json`), topic suggestions
  (private), and the "All state agencies" marker, published once two votes agree.
- **Audit** (`--audit-sample`): an independent re-check of about 2% of reviews; only counts are published
  (`audit.json`).
- **Related bills** (`--related-bills`): embeddings of caption and summary; top five neighbours at 0.5 cosine or
  more (`related.json`).

## Re-review batches

A change that should reach bills already reviewed declares them in `scripts/review_batches/<name>.json` (#17). Merging
the file to `main` is the approval: the next review run starts it.

```json
{"name": "2027-01-example", "reason": "Why these bills should be reviewed again.", "limit_usd": 3, "paused": false,
 "groups": [{"rule": "How these bills were picked.", "bills": ["HB1", "SB2"], "more_room": false}]}
```

- **Before merging**: `python scripts/rereview_batches.py preview <name>` prints the bills, the count, the usual cost
  and the most it could cost, from the site's public data and without a call. Put its output in the pull request.
- **What runs**: each listed bill once, with today's request, after new bills and new texts. A cut-off or unusable
  answer is tried again with more room, at most twice; `more_room` starts at the largest answer limit. The new review
  replaces the old one unless it is unfinished or its summary could not be verified. A bill that gets a new version
  first is settled by that version's review.
- **The limit** is required (at most $25). A bill starts only if everything it can lead to fits under what is left, at
  the ledger's upper bounds, and a call that would still pass the limit is refused before it is sent. Later calls the
  new review causes (headline, scope votes, fiscal check, audit) count too. New bills go on when a batch is full. Raise
  `limit_usd` to continue, or set `"paused": true` to stop it at the next run.
- **The first batch**, `2026-12-family-law`, adds the Family law area: bills with an official Family subject or a change
  to the Family Code outside juvenile justice, a 60-bill check for misses, and seven reviews that looked cut off.
- **Progress** is in the run's log ("Batch ...: 12 of 60 bills settled, $0.31 of $3.00 spent") and in
  `<cache>/batches/<name>.json`, which holds the ledger key of every call made for the batch. Never delete it while the
  batch file is there: the batch would start over (answers already paid for are still read from the cache).
- **On the server**: `python scripts/rereview_batches.py check --cache-dir <cache>` changes nothing. It counts reviews
  whose saved request or answer is missing, shows what the reviews were made with (policy areas, answer limit, agency
  edition) and how far each batch is.

## Publishing rule

A bill appears in any published file only while its review was read from Markdown whose hash matches a text version
the site serves. Re-rendered but identical text keeps its review at no cost; a real content change waits for
re-review, and when many texts change at once (a converter change) only `--allow-text-rereview N` of them are
re-reviewed. A field whose claims all failed verification is left out, and the site falls back to caption rules.

Published: `tags.json` (also as content-addressed shards under `shards/` with `tags-index.json`), `extras.json`
(likewise sharded), `highlights/<BILL>.json`, `changes/`, `fiscal/`, `audit.json`, `related.json` and `status.json`
(what the worker is doing, read by the Review progress page). Full review bundles stay private in the cache.

Two reviewed tables refine agencies: `scripts/statutory_definitions.json` (statute definitions sent to Luna) and
`scripts/agency_name_definitions.json` (publish time only, maps "the department" to a registry agency when the
amended chapter defines it).

## Production

The unit runs `--execute --input markdown --stages --suggest-topics --audit-sample --related-bills --workers 6
--order reverse --restart-on-update --law-context --daily-budget 5 --run-budget 5` (see `scripts/texas-bill-review.service`
for the full line).

- Each run lasts up to `--max-minutes` (55). The timer starts the next run two minutes after one ends. A run that
  spent nothing and changed nothing makes the next start wait up to 30 minutes for new data or code; delete
  `<cache>/idle.json` to start at once.
- **Deploying**: with `--restart-on-update` a run checks for new code every five minutes, finishes the bills in
  progress and exits, and the next start pulls. Never kill a run to deploy: a call cut off mid-request is held.
- **Pausing**: stop and disable `texas-bill-review.timer`. The site and data jobs are independent of it.
- **Logs**: `journalctl -u texas-bill-review.service`. Every stopped, failed, held or deferred line ends with the
  next step.

## Spending guard

Every provider call goes through the vendored cth.flex library (`scripts/vendor/cth_flex`, imported only by
`scripts/flex_boundary.py`). Before each call a durable ledger (`<cache>/budget.json`) reserves an upper bound;
cached responses (`<cache>/responses/`) make no call.

- Ceilings: `--daily-budget` (default $1, maximum $5 per Chicago day) and `--run-budget` ($0.10). Production runs
  both at $5; reaching the daily limit pauses the run normally (exit 0) and queued work resumes the next day.
  `--no-spending-cap` still exists to skip only the ceilings; reservations, the ledger and double-billing checks apply.
- **Held calls**: a call whose outcome is unknown (timeout, 5xx after sending) is booked at its upper bound, never
  resent, and only its bill waits. Three held calls in 30 minutes, or ten in 24 hours, stop all new calls.
- **Releasing**: after checking the provider's usage log, with no run active, as the service user:
  `python scripts/flex_boundary.py --cache-dir <cache>` lists held calls; `--release <key>` releases one (its bill
  sends once more); `--hold <key>` holds a row a stopped run left pending. Never hand-edit the ledger.
- Quota, billing or key errors stop the worker and later starts wait an hour; delete `<cache>/account_stop.json` to
  retry sooner. Flex capacity refusals only set the bill aside until the provider's retry-after.

## Server setup

Account `texas-bill-review`, with `/var/lib/texas-bill-review/{repository,venv,cache}`. The repository stays on
`main` and pulls with `--ff-only`. `OPENAI_API_KEY` lives only in root-owned, mode 0600
`/etc/texas-bill-review.env`. Private cache directories must never be added to the web root or to git.

The earlier detailed extraction contract is preserved on the
[`archive/detailed-extraction-v1`](https://github.com/ctharvey/texas_bill_tracker/tree/archive/detailed-extraction-v1)
branch.
