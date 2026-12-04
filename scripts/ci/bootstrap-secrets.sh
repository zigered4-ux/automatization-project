#!/usr/bin/env bash
set -euo pipefail
: "${API_KEY:?}" "${READ_ACCESS_KEY_ID:?}" "${READ_SECRET_ACCESS_KEY:?}" "${WRITE_ACCESS_KEY_ID:?}" "${WRITE_SECRET_ACCESS_KEY:?}" "${GHCR_USER:?}" "${GHCR_TOKEN:?}" "${TLS_CERT:?}" "${TLS_KEY:?}"
kubectl create namespace credit --dry-run=client -o yaml | kubectl apply -f -
kubectl -n credit create secret generic credit-api-secret --from-literal=API_KEY="$API_KEY" --from-literal=AWS_ACCESS_KEY_ID="$READ_ACCESS_KEY_ID" --from-literal=AWS_SECRET_ACCESS_KEY="$READ_SECRET_ACCESS_KEY" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n credit create secret generic credit-training-secret --from-literal=AWS_ACCESS_KEY_ID="$WRITE_ACCESS_KEY_ID" --from-literal=AWS_SECRET_ACCESS_KEY="$WRITE_SECRET_ACCESS_KEY" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n credit create secret docker-registry regcred --docker-server=ghcr.io --docker-username="$GHCR_USER" --docker-password="$GHCR_TOKEN" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n credit create secret tls credit-tls --cert="$TLS_CERT" --key="$TLS_KEY" --dry-run=client -o yaml | kubectl apply -f -
