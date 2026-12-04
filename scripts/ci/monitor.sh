#!/usr/bin/env bash
set -euo pipefail
kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 19090:9090 >/tmp/credit-prometheus-forward.log 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
for i in $(seq 1 30); do
  if curl -fsS --max-time 5 -G http://127.0.0.1:19090/api/v1/query --data-urlencode 'query=sum(up{namespace="credit",service="credit-api"} == 1)' | python3 -c 'import sys,json; d=json.load(sys.stdin); assert d["status"]=="success" and d["data"]["result"] and float(d["data"]["result"][0]["value"][1])>=2'; then
    echo 'Prometheus: at least two healthy API targets'; exit 0
  fi
  sleep 5
done
exit 1
