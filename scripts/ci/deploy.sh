#!/usr/bin/env bash
set -Eeuo pipefail
environment=${1:?staging or production}
: "${API_IMAGE:?Set API_IMAGE}" "${FRONTEND_IMAGE:?Set FRONTEND_IMAGE}" "${TRAINER_IMAGE:?Set TRAINER_IMAGE}" "${STORAGE_URI:?Set STORAGE_URI}" "${INGRESS_HOST:?Set INGRESS_HOST}" "${API_KEY:?Set API_KEY}"
[[ "$environment" == staging || "$environment" == production ]]
[[ "$STORAGE_URI" == s3://* ]]
[[ "$INGRESS_HOST" =~ ^[a-zA-Z0-9.-]+$ ]]
for image in "$API_IMAGE" "$FRONTEND_IMAGE" "$TRAINER_IMAGE"; do [[ "$image" =~ ^[a-zA-Z0-9./_:@-]+$ ]]; done
kubectl create namespace credit --dry-run=client -o yaml | kubectl apply -f -
for name in credit-api-secret credit-training-secret credit-tls regcred; do kubectl -n credit get secret "$name" >/dev/null; done
kubectl -n credit create configmap credit-runtime --from-literal=STORAGE_URI="$STORAGE_URI" --from-literal=REGISTRY_URI="${STORAGE_URI%/}/registry" --dry-run=client -o yaml | kubectl apply -f -
old_api=$(kubectl -n credit get deploy credit-api -o jsonpath='{.spec.template.spec.containers[0].image}' --ignore-not-found)
old_front=$(kubectl -n credit get deploy credit-frontend -o jsonpath='{.spec.template.spec.containers[0].image}' --ignore-not-found)
old_trainer=$(kubectl -n credit get cronjob credit-drift -o jsonpath='{.spec.jobTemplate.spec.template.spec.containers[0].image}' --ignore-not-found)
manifest=$(mktemp)
pf_pid=""
cleanup() {
  [[ -z "$pf_pid" ]] || kill "$pf_pid" 2>/dev/null || true
  rm -f "$manifest"
}
rollback() {
  code=$?
  trap - ERR
  echo 'Deployment failed. Restoring previous images if present.' >&2
  if [[ -n "$old_api" ]]; then kubectl -n credit set image deploy/credit-api api="$old_api" || true; fi
  if [[ -n "$old_front" ]]; then kubectl -n credit set image deploy/credit-frontend frontend="$old_front" || true; fi
  if [[ -n "$old_trainer" ]]; then kubectl -n credit patch cronjob credit-drift --type=json -p "[{\"op\":\"replace\",\"path\":\"/spec/jobTemplate/spec/template/spec/containers/0/image\",\"value\":\"$old_trainer\"}]" || true; fi
  if [[ -n "$old_api" ]]; then kubectl -n credit rollout status deploy/credit-api --timeout=300s || true; fi
  if [[ -n "$old_front" ]]; then kubectl -n credit rollout status deploy/credit-frontend --timeout=300s || true; fi
  exit "$code"
}
trap cleanup EXIT
trap rollback ERR
kubectl kustomize "deployment/kubernetes/overlays/$environment" | sed -e "s|credit-api:local|$API_IMAGE|g" -e "s|credit-frontend:local|$FRONTEND_IMAGE|g" -e "s|credit-trainer:local|$TRAINER_IMAGE|g" -e "s|credit.example.test|$INGRESS_HOST|g" > "$manifest"
kubectl apply --dry-run=server -f "$manifest" >/dev/null
kubectl apply -f "$manifest"
kubectl -n credit rollout status deploy/credit-api --timeout=300s
kubectl -n credit rollout status deploy/credit-frontend --timeout=300s
kubectl -n credit port-forward svc/credit-api 18000:8000 >/tmp/credit-port-forward.log 2>&1 &
pf_pid=$!
bash scripts/ci/smoke.sh http://127.0.0.1:18000
if [[ "${CHECK_MONITORING:-0}" == 1 ]]; then
  bash scripts/ci/monitor.sh
fi
trap - ERR
