#!/bin/sh
# Start the server jobs the deployer asked for (marker files in /var/lib/texas-bill-atlas/refresh), one at a time.
# Runs as root from texas-bill-refresh.service. The installed copy (/usr/local/lib/texas-bill-atlas/) is what runs,
# never the repository's, and only the fixed job names below are honoured: never the review unit.
set -u
dir=${TBA_REFRESH_DIR:-/var/lib/texas-bill-atlas/refresh}  # Override for tests only.
[ -d "$dir" ] && [ ! -L "$dir" ] || exit 0
status=0
run() {
    unit="texas-bill-$1.service"
    # A run already in progress took its code before this push; wait for it, then run again with the new code.
    case "$(systemctl show -p ActiveState --value "$unit")" in
        activating|active|reloading) echo "$unit already running; waiting for it first"; systemctl start "$unit" ;;
    esac
    echo "Starting $unit"
    if systemctl start "$unit"; then return 0; fi
    echo "$unit failed"
    status=1
    return 1
}
for job in members law data agent og; do
    [ -e "$dir/$job" ] || [ -L "$dir/$job" ] || continue
    rm -f "$dir/$job"  # Before starting: a marker written during the run triggers one more run afterwards.
    # The data job writes the static / and /today pages from the agent job's pages.json, so a new agent build
    # reaches them only when data runs after it (tests/test_deploy_refresh.py).
    if run "$job" && [ "$job" = agent ]; then
        echo "Agent pages rebuilt; running data again to publish them"
        run data
    fi
done
exit $status
