#!/usr/bin/env bash
# Start "Roto live" on the given branch, trying again if GitHub refuses. The feed is a chain (each run starts the next), so one failed request would
# otherwise stop it until a cron trigger got through, which can take many hours. A request that fails but still created the run is harmless to repeat:
# the concurrency group keeps at most one run waiting.
#   bash requeue.sh <branch>
for pause in 0 10 30 60; do
  sleep "$pause"
  gh workflow run roto-live.yml --repo "$GITHUB_REPOSITORY" --ref "$1" && exit 0
done
exit 1
