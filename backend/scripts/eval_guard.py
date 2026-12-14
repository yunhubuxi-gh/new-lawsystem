# -*- coding: utf-8 -*-
"""E2 防幻觉消融实验（方案表 9-2）。

设计依据（实测发现）：本系统的法条依据不是模型在正文里自由书写的，而是以结构化字段
evidences 挂在每个风险条款下，正文只讲道理、不复述条号。因此「正文引用错误率」无从谈起，
真正要审计的是 evidences 本身：

    风险条款数     = 判为高风险 / 中风险的条款数
    有证据条款数   = 至少挂了一条法条证据的风险条款数
    证据覆盖率     = 有证据条款数 / 风险条款数
    可溯源证据数   = 能在 kb_article 里找到对应记录的证据条数
    查无条号数     = 法律名与条号在知识库中均查不到（编造法条）
    证据可溯源率   = 可溯源证据数 / 证据总数

对比 Guard 开启 / 关闭两组，看关闭校验后：
    a) 是否出现查无条号的编造证据；
    b) 无证据的风险条款（只下结论不给依据）是否变多；
    c) 输出是否直接失败（格式不合格时无人兜底）。

用法：
    python scripts/eval_guard.py --audit-only                          # 审计 E3 已有报告（ON 组，零成本）
    python scripts/eval_guard.py --guard-off --only C01 C04 C07 C10    # 关 Guard 重跑（OFF 组）
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from typing import Any, Dict, List

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(BASE))
sys.path.insert(0, BASE)

from sqlalchemy import select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.biz import BizReviewTask  # noqa: E402
from app.services import review_service  # noqa: E402
from app.services.article_resolver import ArticleResolver  # noqa: E402
from eval_data.contracts import CONTRACTS  # noqa: E402
from eval_review import ensure_eval_user, latest  # noqa: E402

OUT_DIR = os.path.join(BASE, "eval_out")
RISK = ("高风险", "中风险")
DEFAULT_OFFLINE = ["C01", "C04", "C07", "C10"]  # 四类各一份，控制对照成本


def audit_report(report: Dict[str, Any], resolver: ArticleResolver) -> Dict[str, Any]:
    risk_clauses = with_ev = 0
    ev_total = ev_ok = ev_missing = 0
    rows: List[Dict[str, Any]] = []
    for c in report["clauses"]:
        evs = c.get("evidences") or []
        if (c.get("risk_level") or "") in RISK:
            risk_clauses += 1
            if evs:
                with_ev += 1
        for e in evs:
            ev_total += 1
            law = e.get("law_name") or ""
            no = e.get("article_no") or ""
            if e.get("article_id"):
                ev_ok += 1
                verdict = "ok"
                aid: Any = e["article_id"]
            else:
                aid = resolver.resolve(law, no) if (law and no) else None
                if aid:
                    ev_ok += 1
                    verdict = "resolvable"   # 条号真实存在，只是未落库关联
                else:
                    ev_missing += 1
                    verdict = "missing"      # 知识库里查无此条
            rows.append({
                "clause_id": c.get("clause_id") or "",
                "risk_level": c.get("risk_level") or "",
                "law_name": law,
                "article_no": no,
                "article_id": aid or "",
                "verdict": verdict,
            })
    return {
        "risk_clauses": risk_clauses,
        "clauses_with_ev": with_ev,
        "coverage": round(with_ev / risk_clauses, 4) if risk_clauses else 0,
        "ev_total": ev_total,
        "ev_ok": ev_ok,
        "ev_missing": ev_missing,
        "traceable_rate": round(ev_ok / ev_total, 4) if ev_total else 0,
        "rows": rows,
    }


def install_guard_off():
    """仅在本进程内把两道 Guard 替换为恒通过，并禁用报告缓存，不改任何源码。"""
    from multi_agents import review_cache as rcache
    from multi_agents.guard_check_agent import GuardCheckAgent
    from multi_agents.post_guard import PostGuardAgent, PostGuardResult
    from multi_agents.schemas import GuardCheckResult

    GuardCheckAgent.check = lambda self, output_dict, evidence_pool, use_llm=True: GuardCheckResult(
        passed=True, message="E2 对照组：Guard 已关闭"
    )
    GuardCheckAgent.programmatic_check = lambda self, output_dict, evidence_pool: (True, [])
    PostGuardAgent.check = (
        lambda self, raw_output, report_dict, laws, attempt=1, **kw: PostGuardResult(
            passed=True, rejected=[], attempt=attempt
        )
    )
    # 报告缓存按合同正文 hash 命中，不绕过的话对照组会直接复用开启组的报告
    rcache.load = lambda key: None
    print("[guard-off] 前置与后置 Guard 已替换为恒通过、报告缓存已禁用（仅本进程生效，源码未改）")


def write_csv(path: str, rows: List[Dict[str, Any]]):
    if not rows:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def print_compare(rows: List[Dict[str, Any]]):
    if not rows:
        print("无结果")
        return
    print("\n" + "=" * 96)
    print(f"{'组':5s}{'合同':>5s}{'风险条款':>9s}{'有证据':>7s}{'覆盖率':>8s}{'证据数':>7s}{'可溯源':>7s}{'查无条号':>9s}")
    print("-" * 96)
    for r in rows:
        print(
            f"{r['group']:5s}{r['contract_id']:>5s}{r['risk_clauses']:>9d}{r['clauses_with_ev']:>7d}"
            f"{r['coverage']:>8.0%}{r['ev_total']:>7d}{r['traceable_rate']:>7.0%}{r['ev_missing']:>9d}"
        )
    print("=" * 96)
    for g in ("ON", "OFF"):
        sub = [r for r in rows if r["group"] == g]
        if not sub:
            continue
        rc = sum(r["risk_clauses"] for r in sub)
        we = sum(r["clauses_with_ev"] for r in sub)
        et = sum(r["ev_total"] for r in sub)
        eo = sum(r["ev_ok"] for r in sub)
        em = sum(r["ev_missing"] for r in sub)
        print(
            f"[{g:2s} 汇总] {len(sub)} 份：风险条款 {rc}，覆盖证据 {we}（{we / rc:.0%}），"
            f"证据 {et} 条可溯源 {eo}（{eo / et:.0%}），查无条号 {em} 条"
        )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--audit-only", action="store_true", help="只审计 E3 已有报告（Guard 开启组）")
    ap.add_argument("--guard-off", action="store_true", help="关闭 Guard 后重跑并审计（对照组）")
    ap.add_argument("--only", nargs="*", default=None, help="指定合同 ID，默认四类各一份")
    ap.add_argument("--summary", default=None, help="审计时使用的 E3 汇总 CSV，默认取最新")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--ts", default=None, help="输出时间戳，便于把 ON/OFF 写进同一批文件")
    args = ap.parse_args()

    if not args.audit_only and not args.guard_off:
        print("请指定 --audit-only（零成本审计）或 --guard-off（对照组）")
        return 1

    ts = args.ts or time.strftime("%Y%m%d_%H%M")
    summary_rows: List[Dict[str, Any]] = []
    detail_rows: List[Dict[str, Any]] = []

    # OFF 组未指定时用四类各一份；ON 组审计必须与之同批，否则两组不可比
    ids = [x.upper() for x in (args.only or (DEFAULT_OFFLINE if args.guard_off else []))]
    ids_filter = set(ids) if ids else None

    # ON 组：审计 E3 已有报告，零成本
    sp = args.summary or latest("e3_summary_{ts}.csv")
    if sp:
        base_rows = list(csv.DictReader(open(sp, encoding="utf-8-sig")))
        targets = {c["id"]: c for c in CONTRACTS}
        picked = [r for r in base_rows if r.get("status") == "SUCCESS" and r.get("contract_id") in targets]
        if ids_filter:
            picked = [r for r in picked if r["contract_id"] in ids_filter]
        print(f"审计 {len(picked)} 份已有报告（Guard 开启组），来源 {os.path.basename(sp)}")
        with SessionLocal() as db:
            resolver = ArticleResolver(db)
            for row in picked:
                cid = row["contract_id"]
                task = db.execute(
                    select(BizReviewTask).where(BizReviewTask.task_no == row.get("task_no"))
                ).scalars().first()
                if task is None:
                    continue
                res = audit_report(review_service.build_report(db, task), resolver)
                summary_rows.append({
                    "group": "ON", "contract_id": cid, "category": targets[cid]["category"],
                    "risk_clauses": res["risk_clauses"], "clauses_with_ev": res["clauses_with_ev"],
                    "coverage": res["coverage"], "ev_total": res["ev_total"], "ev_ok": res["ev_ok"],
                    "ev_missing": res["ev_missing"], "traceable_rate": res["traceable_rate"],
                })
                for r in res["rows"]:
                    r.update({"group": "ON", "contract_id": cid})
                    detail_rows.append(r)
                print(f"  ON  {cid} 风险条款{res['risk_clauses']:>3d} 有证据{res['clauses_with_ev']:>3d} "
                      f"证据{res['ev_total']:>3d} 查无{res['ev_missing']}")
    else:
        print("未找到 E3 汇总 CSV，本次只输出 OFF 组")

    if args.guard_off:
        install_guard_off()
        targets = [c for c in CONTRACTS if c["id"] in ids]
        user = ensure_eval_user()
        for c in targets:
            print(f"[{c['id']}] {c['category']} {c['title']}（Guard OFF）", flush=True)
            with SessionLocal() as db:
                task = review_service.submit_task(
                    db, user,
                    doc_text=c["text"],
                    doc_name=f"{c['id']}-{c['title']}-guardoff.txt",
                    our_role=c.get("our_role", "甲方"),
                    focus="", doc_type=c["category"],
                    file_hash=review_service.sha256_text(c["text"] + f"#guardoff-{time.time_ns()}"),
                )
                task_id = task.id
            review_service.wait_for_task(task_id, timeout=args.timeout)
            with SessionLocal() as db:
                task = db.get(BizReviewTask, task_id)
                if task is None or task.status != "SUCCESS":
                    status = getattr(task, "status", "MISSING")
                    err = (getattr(task, "error_msg", "") or "")[:60]
                    print(f"  !! {c['id']} 未成功：{status} {err}")
                    summary_rows.append({
                        "group": "OFF", "contract_id": c["id"], "category": c["category"],
                        "risk_clauses": 0, "clauses_with_ev": 0, "coverage": 0,
                        "ev_total": 0, "ev_ok": 0, "ev_missing": 0, "traceable_rate": 0,
                    })
                    continue
                report = review_service.build_report(db, task)
                res = audit_report(report, resolver := ArticleResolver(db))
            summary_rows.append({
                "group": "OFF", "contract_id": c["id"], "category": c["category"],
                "risk_clauses": res["risk_clauses"], "clauses_with_ev": res["clauses_with_ev"],
                "coverage": res["coverage"], "ev_total": res["ev_total"], "ev_ok": res["ev_ok"],
                "ev_missing": res["ev_missing"], "traceable_rate": res["traceable_rate"],
            })
            for r in res["rows"]:
                r.update({"group": "OFF", "contract_id": c["id"]})
                detail_rows.append(r)
            print(f"  <- 风险条款{res['risk_clauses']} 有证据{res['clauses_with_ev']} "
                  f"证据{res['ev_total']} 可溯源{res['traceable_rate']:.0%} 查无{res['ev_missing']} "
                  f"guard={report['guard_status']}", flush=True)

    write_csv(os.path.join(OUT_DIR, f"e2_summary_{ts}.csv"), summary_rows)
    write_csv(os.path.join(OUT_DIR, f"e2_detail_{ts}.csv"), detail_rows)
    print_compare(summary_rows)
    print(f"\n结果：e2_summary_{ts}.csv / e2_detail_{ts}.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
