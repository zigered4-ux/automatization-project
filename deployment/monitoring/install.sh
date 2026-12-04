#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
: "${GRAFANA_ADMIN_PASSWORD:?Set GRAFANA_ADMIN_PASSWORD}"
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts --force-update
helm repo add grafana https://grafana.github.io/helm-charts --force-update
helm repo add traefik https://traefik.github.io/charts --force-update
helm repo update
kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply -f -
kubectl create namespace ingress-system --dry-run=client -o yaml | kubectl apply -f -
kubectl -n monitoring create secret generic credit-grafana-admin --from-literal=admin-user=admin --from-literal=admin-password="$GRAFANA_ADMIN_PASSWORD" --dry-run=client -o yaml | kubectl apply -f -
extra=()
if [[ -n "${ALERT_WEBHOOK_URL:-}" ]]; then
  kubectl -n monitoring create secret generic credit-alert-webhook --from-literal=url="$ALERT_WEBHOOK_URL" --dry-run=client -o yaml | kubectl apply -f -
  extra=(-f webhook-values.yaml)
fi
helm upgrade --install monitoring prometheus-community/kube-prometheus-stack --version "${PROM_CHART_VERSION:-69.8.2}" -n monitoring -f prometheus-values.yaml "${extra[@]}" --wait --timeout 15m
kubectl apply -f log-rules.yaml
helm upgrade --install loki grafana/loki --version "${LOKI_CHART_VERSION:-6.29.0}" -n monitoring -f loki-values.yaml --wait --timeout 15m
helm upgrade --install alloy grafana/alloy --version "${ALLOY_CHART_VERSION:-0.12.0}" -n monitoring -f alloy-values.yaml --wait --timeout 10m
helm upgrade --install traefik traefik/traefik --version "${TRAEFIK_CHART_VERSION:-34.4.1}" -n ingress-system --set service.type=LoadBalancer --wait --timeout 10m
kubectl apply -f metrics.yaml
kubectl -n monitoring create configmap credit-dashboard --from-file=dashboard.json --dry-run=client -o yaml | kubectl apply -f -
kubectl -n monitoring label configmap credit-dashboard grafana_dashboard=1 --overwrite
