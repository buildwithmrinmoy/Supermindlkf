#!/usr/bin/env bash
# Runs as root on the VPS after GitHub has tested the exact bundled commit.
set -euo pipefail
bundle=${1:?Usage: aapanel-deploy.sh BUNDLE COMMIT}
commit=${2:?Usage: aapanel-deploy.sh BUNDLE COMMIT}
[[ "$bundle" =~ ^/tmp/supermind-[0-9]+-[0-9]+\.bundle$ ]] || exit 1
[[ "$commit" =~ ^[0-9a-f]{40}$ ]] || exit 1
base=/www/supermind-portal
repo=$base/repository
venv=$base/venv
panel_python=/www/server/panel/pyenv/bin/python3
helper=$(mktemp /tmp/supermind-control-XXXXXX.py)
trap 'rm -f -- "$bundle" "$helper"' EXIT
exec 9>"$base/.deploy.lock"
flock -n 9 || { echo 'Another portal deployment is running'; exit 1; }
cd "$repo"
git_repo() { git -c safe.directory="$repo" "$@"; }
git_repo diff --quiet && git_repo diff --cached --quiet || { echo 'Resolve tracked server edits before deployment'; exit 1; }
previous=$(git_repo rev-parse HEAD)
git_repo fetch --no-tags "$bundle" HEAD
[[ "$(git_repo rev-parse FETCH_HEAD)" == "$commit" ]] || { echo 'Bundle does not match tested commit'; exit 1; }
if git_repo ls-tree -r --name-only "$commit" | grep -Eq '(^|/)(\.env|\.env\.local|[^/]+\.db|[^/]+\.sqlite3)$'; then
  echo 'Refusing a release containing credentials or runtime databases'; exit 1
fi
git_repo show "$commit:deploy/aapanel_project.py" > "$helper"
control() { "$panel_python" "$helper" "$1"; }
existed=false
if control exists; then
  existed=true
  control status || { echo 'Portal is stopped; start it deliberately in aaPanel before deploying'; exit 1; }
fi
changed=false
rollback() {
  result=$?
  trap - ERR
  if [[ "$changed" == true ]]; then
    echo "Deployment failed; restoring code $previous"
    control stop || true
    git_repo reset --hard "$previous" || true
    "$venv/bin/pip" install --disable-pip-version-check -q -r CyptoApplication/requirements.txt || true
    if [[ "$existed" == true ]]; then control start || true; fi
    echo 'Database and credentials were preserved; pre-deploy database backup is retained.'
  fi
  exit "$result"
}
trap rollback ERR
if [[ "$existed" == true ]]; then control stop; fi
changed=true
if [[ -f "$base/shared/portal.db" ]]; then
  "$venv/bin/python" - "$base" <<'PY'
from pathlib import Path
import sqlite3, sys, time
root = Path(sys.argv[1])
with sqlite3.connect(root / "shared/portal.db") as source:
    with sqlite3.connect(root / f"backups/portal-{time.time_ns()}.db") as target:
        source.backup(target)
PY
fi
git_repo reset --hard "$commit"
chown -R www:www "$repo"
"$venv/bin/pip" install --disable-pip-version-check -q -r CyptoApplication/requirements.txt
"$venv/bin/python" deploy/bootstrap.py
"$venv/bin/python" -m compileall -q CyptoApplication/app
control create
control start
ready=false
for attempt in {1..30}; do
  if curl --fail --silent --show-error --max-time 5 http://127.0.0.1:8000/ready >/dev/null 2>&1; then
    ready=true
    break
  fi
  sleep 2
done
[[ "$ready" == true ]] || { echo 'Database/Redis/scheduler readiness failed'; false; }
control status
trap - ERR
echo "Deployed $commit to aaPanel; database, Redis and scheduler readiness passed."