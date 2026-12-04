import argparse
import asyncio
import json
import os
import time

import httpx
import numpy as np
import pandas as pd

from credit_scoring.common import FEATURES, write_json


async def run(url, rows, concurrency, count, api_key):
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    semaphore = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(limits=limits, timeout=10, headers={"X-API-Key": api_key}) as client:
        async def send(i):
            async with semaphore:
                start = time.perf_counter()
                try:
                    response = await client.post(url, json={"customer_key": f"benchmark-{i}", "features": rows[i % len(rows)]})
                    status = response.status_code
                except httpx.HTTPError:
                    status = 0
                return status, time.perf_counter() - start

        for i in range(10):
            await send(i)
        start = time.perf_counter()
        responses = await asyncio.gather(*(send(i) for i in range(count)))
        elapsed = time.perf_counter() - start
    success = [duration for status, duration in responses if status == 200]
    return {"concurrency": concurrency, "requests": count, "successful": len(success),
            "error_rate": 1 - len(success) / count, "requests_per_second": len(success) / elapsed,
            "p50_ms": float(np.percentile(success, 50) * 1000) if success else None,
            "p95_ms": float(np.percentile(success, 95) * 1000) if success else None}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8000/api/predict")
    parser.add_argument("--data", default="data/processed/test.csv")
    parser.add_argument("--output", default="reports/http_load.json")
    parser.add_argument("--requests", type=int, default=200)
    args = parser.parse_args()
    rows = pd.read_csv(args.data)[FEATURES].to_dict(orient="records")
    results = [asyncio.run(run(args.url, rows, concurrency, args.requests, os.getenv("API_KEY", ""))) for concurrency in (1, 8, 32)]
    write_json(args.output, results)
    print(json.dumps(results, indent=2))
    if any(result["error_rate"] > 0.01 for result in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
