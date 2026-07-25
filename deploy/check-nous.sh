#!/bin/sh
# Operator health check for the nous harness container.
#
# Companion to deploy/nous-reminders/scripts/check.sh, which checks the
# reminders stack. It lives here rather than there because that script belongs
# to the nous-reminders repository and runs in that project's compose context,
# where the `nous` service does not exist.
#
# Run from the directory holding docker-compose.yml:
#   sh deploy/check-nous.sh
set -eu

# A stuck reader holds back WAL checkpoints indefinitely; the file grows until
# disk or latency notices. 64 MiB is far above a healthy steady state.
WAL_LIMIT_BYTES="${NOUS_WAL_LIMIT_BYTES:-67108864}"

# The API binds peter-sys's Tailscale address (docker-compose.yml `command:`),
# not loopback, and every route including /health requires the bearer token now
# that [server].host is not 127.0.0.1. Keep this in step with that bind.
HEALTH_URL="${NOUS_HEALTH_URL:-http://100.105.88.79:8321/health}"

docker compose exec -T \
    -e WAL_LIMIT_BYTES="$WAL_LIMIT_BYTES" \
    -e HEALTH_URL="$HEALTH_URL" \
    nous python -c '
import json
import os
import sys
import urllib.request

request = urllib.request.Request(
    os.environ["HEALTH_URL"],
    headers={"Authorization": "Bearer " + os.environ.get("HARNESS_TOKEN", "")},
)
with urllib.request.urlopen(request, timeout=5) as response:
    report = json.load(response)

worker = report["worker"]
queue = report["jobs"]
print("Harness status: " + report["status"])
print(
    "Worker: alive="
    + str(worker["alive"])
    + " since_last_iteration="
    + str(worker["seconds_since_last_iteration"])
    + "s crashes="
    + str(worker["crash_count"])
)
print(
    "Jobs: queued="
    + str(queue["queued"])
    + " running="
    + str(queue["running"])
    + " dead="
    + str(queue["dead"])
)
llm = report.get("llm")
if llm:
    print("Last LLM call: " + str(llm["last_call_at"]) + " ok=" + str(llm["last_call_ok"]))

limit = int(os.environ["WAL_LIMIT_BYTES"])
try:
    wal_bytes = os.path.getsize("/data/harness.db-wal")
except OSError:
    wal_bytes = 0
print("WAL size: " + str(wal_bytes) + " bytes")

problems = []
if report["status"] != "ok":
    problems.append("harness reports " + report["status"])
if wal_bytes > limit:
    problems.append("WAL exceeds " + str(limit) + " bytes; a reader may be blocking checkpoints")
if problems:
    raise SystemExit("; ".join(problems))
'
