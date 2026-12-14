# -*- coding: utf-8 -*-
"""E4 并发压测（方案表 9-2 选做项）。

只打只读接口，不触发模型调用，因此不消耗额度。

场景：
    任务列表  GET /api/v1/review/tasks        纯数据库查询（分页 + 关联统计）
    知识库检索 GET /api/v1/kb/search           走 BM25 混合检索，CPU 密集，最接近真实负载

用法：
    python scripts/loadtest.py --base http://127.0.0.1:8010 --concurrency 10 --total 100
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Tuple

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "eval_out")
USERNAME = "eval_bot"
PASSWORD = "eval_only_2026"


def http_json(url: str, method: str = "GET", payload: Dict[str, Any] | None = None,
              token: str | None = None, timeout: float = 120.0) -> Tuple[int, Any, float]:
    data = None
    headers = {"Content-Type": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            elapsed = (time.perf_counter() - t0) * 1000
            try:
                return resp.status, json.loads(body), elapsed
            except json.JSONDecodeError:
                return resp.status, None, elapsed
    except urllib.error.HTTPError as exc:
        elapsed = (time.perf_counter() - t0) * 1000
        return exc.code, None, elapsed
    except Exception:  # noqa: BLE001
        return 0, None, (time.perf_counter() - t0) * 1000


def one_request(url: str, token: str) -> Tuple[float, int]:
    code, _, ms = http_json(url, token=token)
    return ms, code


def percentile(values: List[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round(p / 100.0 * (len(ordered) - 1))))
    return ordered[idx]


def run_scenario(name: str, url: str, token: str, concurrency: int, total: int) -> Dict[str, Any]:
    print(f"[{name}] 并发 {concurrency} × {total} 次 …", flush=True)
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(lambda _: one_request(url, token), range(total)))
    wall = time.perf_counter() - t0
    lat = [ms for ms, code in results if code == 200]
    errors = [code for _, code in results if code != 200]
    row = {
        "场景": name,
        "并发": concurrency,
        "请求数": total,
        "成功率": round(len(lat) / total, 4) if total else 0,
        "错误数": len(errors),
        "吞吐(请求/秒)": round(total / wall, 1) if wall else 0,
        "均值(ms)": round(sum(lat) / len(lat), 1) if lat else 0,
        "P50(ms)": round(percentile(lat, 50), 1),
        "P95(ms)": round(percentile(lat, 95), 1),
        "P99(ms)": round(percentile(lat, 99), 1),
        "最大(ms)": round(max(lat), 1) if lat else 0,
        "错误码": ",".join(sorted({str(c) for c in errors}))[:40],
    }
    print(
        f"  -> 成功率 {row['成功率']:.0%} 吞吐 {row['吞吐(请求/秒)']}  "
        f"均值 {row['均值(ms)']}ms P95 {row['P95(ms)']}ms P99 {row['P99(ms)']}ms",
        flush=True,
    )
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8010")
    ap.add_argument("--concurrency", type=int, default=10)
    ap.add_argument("--total", type=int, default=100)
    ap.add_argument("--ts", default=None)
    args = ap.parse_args()

    base = args.base.rstrip("/")
    code, body, _ = http_json(base + "/api/v1/auth/login", "POST",
                              {"username": USERNAME, "password": PASSWORD})
    if code != 200 or not (body or {}).get("data"):
        print(f"登录失败 HTTP {code}，请确认服务已启动、评测账号存在（{USERNAME}）")
        return 1
    token = body["data"]["access_token"]
    print(f"登录成功，用户 {body['data']['user'].get('username')}")

    # 预热：避免首个请求承担连接建立与首次检索加载的额外开销
    http_json(base + "/api/v1/review/tasks?page=1&page_size=10", token=token)
    http_json(base + "/api/v1/kb/search?q=" + urllib.parse.quote("试用期最长多久"), token=token)

    rows = [
        run_scenario("任务列表", base + "/api/v1/review/tasks?page=1&page_size=10",
                     token, args.concurrency, args.total),
        run_scenario("知识库检索", base + "/api/v1/kb/search?q=" + urllib.parse.quote("试用期最长多久"),
                     token, args.concurrency, args.total),
    ]

    ts = args.ts or time.strftime("%Y%m%d_%H%M")
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, f"e4_loadtest_{ts}.csv")
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"\n结果：{os.path.basename(path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
