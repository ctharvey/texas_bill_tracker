# Sync service deployment

Runs `scripts/sync_service.py` (standard library only) in a locked-down container on the hosting network
`edge-bills`, which only the shared gateway and this container join. The gateway route and network belong to
cth.hosting (`gateway/sites.d/09-billatlas.org.caddy`; `07-bills.ctharvey.me.caddy` serves the old name;
`docs/gateway-migration.md`).

It also serves agents' `/search` and the law pages no bill touches yet: the gateway sends a `/law/<CODE>/<key>` address
here when `live/share/law/` has no page for it, and `scripts/law_on_demand.py` renders it from `live/law` inside the
current site shell (`/site/current/shell.html`), or answers 404 for a key not in the law copy. These pages are marked
`noindex, follow`, except sections of the search codes (`SEARCH_CODES` in `scripts/atlas/feeds/statutes/parse.py`: Penal,
Family, Transportation and Property), which are indexable (#60).
If this container cannot be reached, the gateway serves the bare app for those addresses instead.

Layout on the VPS (root-owned except the database directory):

- `/srv/sites/texas-bill-atlas/sync/compose.yaml` - a copy of `deploy/sync/compose.yaml`.
- `/srv/sites/texas-bill-atlas/sync/sync.env` - `PYTHON_IMAGE` (pinned digest), `SYNC_USER` (uid:gid of
  texas-bill-atlas), `SYNC_APP` (the extracted release below). No secrets.
- `/srv/sites/texas-bill-atlas/sync/app/<commit>/scripts/` - the whole `scripts/` folder of that main commit, so moving
  code between files needs no change here. Extract it with
  `git --git-dir=/var/lib/texas-bill-atlas/repository.git archive --format=tar -o /tmp/sync-app.tar <commit> scripts`, then
  `mkdir app/<commit> && tar -xf /tmp/sync-app.tar -C app/<commit>`. Releases extracted before this layout (flat files
  directly in `app/<commit>/`) only work with the previous compose command, `/app/sync_service.py`.
- `/var/lib/texas-bill-atlas/sync/` - SQLite database, mode 0700, owned by texas-bill-atlas. It holds key hashes,
  watchlists, filters, followed legislators' member codes, saved searches and the theme choice only. It is backed up
  daily, locally and off-site, and kept 7 days in each place (below); people also keep their lists on each device.

Daily backup (issue #47): `texas-bill-atlas-sync-backup.timer` runs `/usr/local/sbin/texas-bill-atlas-sync-backup`
(`deploy/sync/backup/`) as root at 04:15 UTC, after the Forgejo off-site job. It runs `sync_backup.py` from the release
in `SYNC_APP` as texas-bill-atlas: `backup` (below), then `prune --keep-days 7`. Then it pushes that one checked file
to its own borg repo at HostBrr, `~/backups/ovh/bill-atlas-sync` (repokey-blake2, so it is encrypted before it
leaves the VPS), and runs `borg prune --keep-within 7d` and `borg compact --threshold 0`. A deleted or expired list is therefore gone
from every backup within 8 days; the privacy policy (`index.html`) and the Saving page
(`src/features/pages/saving.js`) say so, so change all three together. Old copies are
deleted at both ends even when the snapshot or the push fails (the job still exits 1), so after 7 days of failed runs no
backup is left: fix a failing job within the week. A failure starts `texas-bill-alert@.service`, like the other units.
No other job may copy the sync database or `sync-backups/`: the nightly `hostbrr-live-data-backup` (cth.backup) leaves
them out, because it keeps archives for months. Last success:
`/var/lib/texas-bill-atlas/sync-backup.last-success`; logs: `journalctl -u texas-bill-atlas-sync-backup`.

The off-site key may prune, unlike the Forgejo key, which HostBrr holds to `--append-only`: append-only prunes free
nothing, and the deletion limit would not hold. It is limited to this one repository instead. A compromised VPS could
delete these off-site archives, but it already holds the live database.

One-time setup on the VPS, as root (HostBrr details: `workspace-meta/.agent/servers.md`, "hostbrr"):

1. `ssh-keygen -t ed25519 -N '' -C ovh-root-bill-atlas-sync -f /root/.ssh/hostbrr_bill_atlas_sync`.
2. On HostBrr (`ssh hostbrr`), add one line to `~/.ssh/authorized_keys`:
   `command="borg serve --restrict-to-repository /home/ctharvey/backups/ovh/bill-atlas-sync",restrict <the .pub line>`.
3. Make a passphrase: `head -c 32 /dev/urandom | base64 > /root/.config/borg/bill-atlas-sync.passphrase`, mode 0600.
4. With the `BORG_*` variables from the script exported, `borg init --encryption=repokey-blake2`, then
   `borg key export :: /root/.config/borg/bill-atlas-sync.key`. Put the passphrase and the exported key in the
   password manager: without them the off-site copies cannot be read.
5. Install the script (mode 0755) to `/usr/local/sbin/` and the two units to `/etc/systemd/system/`, then
   `systemctl daemon-reload && systemctl start texas-bill-atlas-sync-backup.service` and check
   `journalctl -u texas-bill-atlas-sync-backup` and `borg list`. Then `systemctl enable --now
   texas-bill-atlas-sync-backup.timer`. The first run's prune deletes every local backup older than 7 days, the
   feature-folders ones included (#46).
6. Restore test: `borg extract ::<archive>` into a scratch directory, then `sync_backup.py check` the file.

Restore from off-site (when the VPS copies are gone): as root, with the `BORG_*` variables exported, `borg list`, then
`borg extract ::<archive>` in a scratch directory, `sync_backup.py check` the extracted file, and follow Restore below.

One-off backup (before any sync deploy): copy `scripts/sync_backup.py` from the reviewed commit, then
`sudo -u texas-bill-atlas python3 sync_backup.py backup`. It writes `/var/lib/texas-bill-atlas/sync-backups/sync-<UTC>.sqlite3`
(directory 0700, file 0600) from one consistent snapshot of the live database, refuses to finish unless the copy passes
`integrity_check`, has the expected `lists` columns, holds readable data in every row, and has the same row count as the
live database had at that moment. It prints only the path, size and counts. `sync_backup.py check <file>` re-checks a
file without changing it. Backups hold lists that were deleted after they were taken; the daily prune removes one-off
backups with the rest after 7 days.

Restore (only after a failed release has damaged lists): `docker compose --env-file sync.env -f compose.yaml stop sync`;
as texas-bill-atlas, move `sync.sqlite3` and any `sync.sqlite3-wal`/`-shm` aside (keep them), copy the checked backup to
`sync.sqlite3` (mode 0600); `docker compose ... up -d`; confirm health returns 200. Links are stored as fingerprints, so
every link that existed at backup time opens its list again; changes made after the backup are lost.

Update: extract a new `app/<commit>`, point `SYNC_APP` at it, then
`docker compose --env-file sync.env -f compose.yaml up -d` and confirm
`https://billatlas.org/api/sync/health` returns 200. Roll back by pointing `SYNC_APP` at the previous commit, as long
as both use the same layout. The compose command and the app folder layout are coupled: switching from flat releases to
`scripts/` releases means replacing `compose.yaml` and `SYNC_APP` together in one `up -d` (keep the old `compose.yaml`),
and rolling back across that change means restoring both. The same holds for the law page arguments (`--law`,
`--statutes`, `--shell` and the `/site` mount): a release older than them does not accept them, so roll back
`compose.yaml` with `SYNC_APP`, and release the gateway's law route to bills-sync only after this container serves
`/law/` (it answers 404 there without those arguments).
The same holds for `--mcp-usage-db` (MCP usage log, `/data/mcp-usage.sqlite3`, a separate file from the lists
database and not in its backup; no identifying data): releases before a13f76e reject it, so roll back `compose.yaml`
with `SYNC_APP`. Read it with `docker exec texas-bill-sync python3 /app/scripts/mcp_usage.py /data/mcp-usage.sqlite3`.
Stopping the container is safe: the site reports sync as unavailable and keeps share links and files working.
