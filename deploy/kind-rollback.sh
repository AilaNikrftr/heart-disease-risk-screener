#!/usr/bin/env bash
# Release-safety checks on the kind cluster, run after kind-smoke.sh:
#  1. a config upgrade creates a new revision, and `helm rollback` restores the
#     previous one;
#  2. an upgrade to an image that can't be pulled fails its readiness wait and
#     Helm rolls it back automatically, leaving the API serving the old data.
set -euo pipefail

RELEASE=${RELEASE:-screener}
CHART=$(cd "$(dirname "$0")" && pwd)/helm/heart-risk-api
DEPLOY="deploy/$RELEASE-heart-risk-api"
PORT=${PORT:-18001}

revision() { helm history "$RELEASE" -o json | python3 -c 'import json,sys; print(json.load(sys.stdin)[-1]["revision"])'; }
log_level() { kubectl get "$DEPLOY" -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="LOG_LEVEL")].value}'; }
image() { kubectl get "$DEPLOY" -o jsonpath='{.spec.template.spec.containers[0].image}'; }

# Helm 4 renamed --atomic to --rollback-on-failure.
if helm upgrade --help | grep -q -- '--rollback-on-failure'; then
  AUTO_ROLLBACK=--rollback-on-failure
else
  AUTO_ROLLBACK=--atomic
fi

base=$(revision)
base_image=$(image)
echo "starting at revision $base ($base_image, LOG_LEVEL=$(log_level))"

# 1. Upgrade, then roll back by hand.
helm upgrade "$RELEASE" "$CHART" --reuse-values --set env.LOG_LEVEL=DEBUG --wait --timeout 180s
[[ $(log_level) == DEBUG ]] || { echo "upgrade didn't apply"; exit 1; }
[[ $(revision) == $((base + 1)) ]]
helm rollback "$RELEASE" "$base" --wait --timeout 180s
[[ $(log_level) == INFO ]] || { echo "rollback didn't restore LOG_LEVEL"; exit 1; }
kubectl rollout status "$DEPLOY" --timeout 120s
echo "manual rollback to revision $base ok"

# 2. A bad release rolls itself back.
before=$(revision)
if helm upgrade "$RELEASE" "$CHART" --reuse-values --set image.tag=does-not-exist \
     "$AUTO_ROLLBACK" --wait --timeout 60s; then
  echo "upgrade to a missing image should have failed"; exit 1
fi
[[ $(image) == "$base_image" ]] || { echo "image is $(image), expected $base_image"; exit 1; }
helm history "$RELEASE" -o json | python3 -c "
import json, sys
h = json.load(sys.stdin)
last = h[-1]
assert last['status'] == 'deployed', last
assert last['revision'] > $before + 1, h  # failed revision + the automatic rollback
assert any(r['status'] == 'failed' for r in h), h
print('history:', [(r['revision'], r['status'], r['description']) for r in h[-3:]])
"
kubectl rollout status "$DEPLOY" --timeout 120s
kubectl wait --for=condition=Ready pod -l app.kubernetes.io/instance="$RELEASE" --timeout 120s

kubectl port-forward "svc/$RELEASE-heart-risk-api" "$PORT:80" >/tmp/screener-rb-pf.log 2>&1 &
PF=$!
trap 'kill $PF 2>/dev/null || true' EXIT
for _ in $(seq 30); do curl -fs "localhost:$PORT/api/health" >/dev/null && break; sleep 1; done
curl -fs "localhost:$PORT/api/screenings" | python3 -c '
import json, sys
rows = json.load(sys.stdin)
assert rows, "screening history is empty after the rollback"
print(f"{len(rows)} stored screening(s) still served after the automatic rollback")
'
echo "rollback checks passed"
