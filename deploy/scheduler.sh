#!/bin/sh
# Weekly batch runner for the container deployment.
#
# Sleeps until the next scheduled slot, runs every saved location once, repeats.
# Deliberately a loop rather than cron: one process, container logs, and it
# survives restarts without a crontab baked into the image.
set -eu

DAY="${SCHEDULE_DAY:-1}"        # 1 = Monday (date +%u)
HOUR="${SCHEDULE_HOUR:-6}"
MINUTE="${SCHEDULE_MINUTE:-30}"

echo "scheduler: weekly batch on day ${DAY} at ${HOUR}:${MINUTE} (container time)"

while true; do
    now_day=$(date +%u)
    now_mins=$(( $(date +%H) * 60 + $(date +%M) ))
    target_mins=$(( HOUR * 60 + MINUTE ))

    days_ahead=$(( DAY - now_day ))
    [ "$days_ahead" -lt 0 ] && days_ahead=$(( days_ahead + 7 ))
    if [ "$days_ahead" -eq 0 ] && [ "$now_mins" -ge "$target_mins" ]; then
        days_ahead=7
    fi
    sleep_seconds=$(( days_ahead * 86400 + (target_mins - now_mins) * 60 ))
    [ "$sleep_seconds" -le 0 ] && sleep_seconds=$(( sleep_seconds + 604800 ))

    echo "scheduler: next run in $(( sleep_seconds / 3600 ))h $(( (sleep_seconds % 3600) / 60 ))m"
    sleep "$sleep_seconds"

    echo "scheduler: starting weekly batch at $(date -Iseconds)"
    # A failing location must not kill the scheduler.
    cd /app/backend && python -m app.cli weekly || echo "scheduler: batch reported failures"
    echo "scheduler: batch finished at $(date -Iseconds)"
    sleep 60
done
