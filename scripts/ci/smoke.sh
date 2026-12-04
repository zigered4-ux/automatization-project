#!/usr/bin/env bash
set -euo pipefail
url="${1:-http://127.0.0.1:8000}"
for i in $(seq 1 40); do
  if curl -fsS --max-time 3 "$url/health/ready" >/dev/null; then break; fi
  sleep 2
  if [[ "$i" == 40 ]]; then exit 1; fi
done
curl -fsS --max-time 5 "$url/health/live" >/dev/null
body=$(python3 - <<'PY'
import json
features = {"LIMIT_BAL": 100000, "SEX": 1, "EDUCATION": 2, "MARRIAGE": 1, "AGE": 30, "PAY_0": 0}
features.update({f"PAY_{i}": 0 for i in range(2,7)})
features.update({f"BILL_AMT{i}": 10000 for i in range(1,7)})
features.update({f"PAY_AMT{i}": 2000 for i in range(1,7)})
print(json.dumps({"customer_key":"ci-smoke", "features":features}))
PY
)
if [[ -n "${API_KEY:-}" ]]; then
  status=$(curl -sS --max-time 15 -o /dev/null -w '%{http_code}' -X POST "$url/api/predict" -H 'Content-Type: application/json' -d "$body")
  [[ "$status" == 401 ]]
fi
status=$(curl -sS --max-time 15 -o /dev/null -w '%{http_code}' -X POST "$url/api/predict" -H 'Content-Type: application/json' -H "X-API-Key: ${API_KEY:-}" -d '{"customer_key":"ci-smoke","features":{}}')
[[ "$status" == 422 ]]
curl -fsS --max-time 15 -X POST "$url/api/predict" -H 'Content-Type: application/json' -H "X-API-Key: ${API_KEY:-}" -d "$body" | python3 -c 'import sys,json; r=json.load(sys.stdin); assert 0<=r["probability"]<=1 and r["version"] and r["arm"] in ("champion","challenger"); print("Prediction smoke test OK")'
curl -fsS --max-time 5 "$url/metrics" | grep -q credit_predictions_total
