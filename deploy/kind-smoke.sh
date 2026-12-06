#!/usr/bin/env bash
# End-to-end check of the Helm chart on a local kind cluster:
# install, score a screening through the Service, read it back from /metrics,
# delete the pod, and confirm the stored screening survives on the volume.
set -euo pipefail

CLUSTER=${CLUSTER:-screener}
RELEASE=${RELEASE:-screener}
IMAGE=heart-risk-api:local
SVC="$RELEASE-heart-risk-api"
PORT=${PORT:-18000}
ROOT=$(cd "$(dirname "$0")/.." && pwd)

if [[ "${SKIP_CLUSTER:-}" != 1 ]] && ! kind get clusters | grep -qx "$CLUSTER"; then
  kind create cluster --name "$CLUSTER" --wait 120s
fi
kubectl config use-context "kind-$CLUSTER" >/dev/null

if [[ "${SKIP_BUILD:-}" != 1 ]]; then
  docker build -t "$IMAGE" "$ROOT/backend"
fi
kind load docker-image "$IMAGE" --name "$CLUSTER"

helm upgrade --install "$RELEASE" "$ROOT/deploy/helm/heart-risk-api" --wait --timeout 180s
helm test "$RELEASE" --timeout 120s

forward() {
  kubectl port-forward "svc/$SVC" "$PORT:80" >/tmp/screener-pf.log 2>&1 &
  PF=$!
  for _ in $(seq 30); do curl -fs "localhost:$PORT/api/health" >/dev/null && return; sleep 1; done
  echo "port-forward never became ready"; cat /tmp/screener-pf.log; exit 1
}
trap 'kill ${PF:-0} 2>/dev/null || true' EXIT
forward

body='{"age":70,"sex":"male","bmi":31,"systolic_bp":160,"diastolic_bp":90,"total_cholesterol":240,"hdl_cholesterol":38,"current_smoker":true,"diabetes":true}'
id=$(curl -fs -X POST "localhost:$PORT/api/screenings" -H 'Content-Type: application/json' -H 'X-Request-ID: smoke-1' -d "$body" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
echo "created screening $id"

metrics=$(curl -fs "localhost:$PORT/metrics")
grep -q '^model_loaded 1.0' <<<"$metrics"
grep -q '^screenings_created_total{band=' <<<"$metrics"
grep -q 'http_requests_total{method="POST",route="/api/screenings",status="201"} 1.0' <<<"$metrics"
echo "metrics ok"

kubectl logs "deploy/$SVC" | grep '"request_id": "smoke-1"' | grep -q '"trace_id"'
echo "json logs ok"

old=$(kubectl get pod -l app.kubernetes.io/instance="$RELEASE" -o jsonpath='{.items[0].metadata.name}')
kill "$PF"
kubectl delete pod "$old" --wait=true
kubectl rollout status "deploy/$SVC" --timeout 120s
kubectl wait --for=condition=Ready pod -l app.kubernetes.io/instance="$RELEASE" --timeout 120s
forward

curl -fs "localhost:$PORT/api/screenings" | python3 -c "
import json, sys
ids = [s['id'] for s in json.load(sys.stdin)]
assert $id in ids, ids
print('screening $id survived the pod restart')
"
echo "smoke test passed"
