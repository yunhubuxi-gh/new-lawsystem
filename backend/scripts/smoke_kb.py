# -*- coding: utf-8 -*-
"""真实库冒烟：只读接口。

不写任何数据，只验证知识库接口能在真实 MySQL（129 部法律 / 10691 条法条）上正确返回。
用法：.venv/Scripts/python.exe scripts/smoke_kb.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["WARMUP_RAG"] = "false"

from fastapi.testclient import TestClient  # noqa: E402

from app.core.security import create_access_token  # noqa: E402
from app.main import app  # noqa: E402

P = "/api/v1/kb"


def main() -> int:
    token, _ = create_access_token(1, "admin", ["ADMIN"])
    h = {"Authorization": f"Bearer {token}"}

    with TestClient(app) as c:
        d = c.get(f"{P}/laws", headers=h).json()["data"]
        print(f"[法律列表] total={d['total']}  首部={d['items'][0]['law_name']}（{d['items'][0]['article_count']} 条）")

        d = c.get(f"{P}/laws/1", headers=h).json()["data"]
        print(
            f"[法律详情] {d['law_name']}  实际条数={d['actual_article_count']}  "
            f"章节={len(d['chapters'])}  首章={d['chapters'][0]['chapter']}({d['chapters'][0]['article_count']})"
        )

        d = c.get(f"{P}/articles", params={"law_id": 2, "page_size": 3}, headers=h).json()["data"]
        print(f"[法条列表] law_id=2 total={d['total']}  前三条={[x['article_no'] for x in d['items']]}")

        d = c.get(f"{P}/articles/1", headers=h).json()["data"]
        print(f"[法条详情] {d['law_name']} {d['article_no']} -> {d['content'][:32]}…")

        d = c.get(f"{P}/search", params={"q": "试用期最长多久", "top_k": 3}, headers=h).json()["data"]
        print(f"[混合检索] '{d['query']}' 命中 {d['total']} 条，{d['elapsed_ms']}ms，后端={d['vector_backend']}")
        for x in d["items"]:
            print(f"    {x['law_name']} {x['article_no']}  score={x['score']}")

        code = c.get(f"{P}/laws").status_code
        print(f"[权限] 未登录访问 /kb/laws -> {code}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
