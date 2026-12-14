# -*- coding: utf-8 -*-
"""E3 端到端风险识别评测（论文骨架实验，方案表 9-2）。

用法：
    python scripts/eval_review.py                 # 跑全部 12 份，已有结果自动跳过
    python scripts/eval_review.py --only C01 C07  # 只跑指定合同
    python scripts/eval_review.py --force         # 忽略已有结果重跑（会重新消耗模型额度）
    python scripts/eval_review.py --summary       # 只基于已有 CSV 重算汇总，不调用模型

输出：
    scripts/eval_out/e3_detail_<ts>.csv    每个标注点的对齐结果
    scripts/eval_out/e3_summary_<ts>.csv   每份合同的指标
    scripts/eval_out/e3_aggregate_<ts>.csv 总体指标

指标口径（与方案表 9-1 一致，另加一档相邻命中）：
    严格召回率 = 等级完全一致的标注点 / 全部标注点
    相邻召回率 = 等级一致或仅相差一级的标注点 / 全部标注点（部分正确）
    宽松召回率 = 被识别为任一风险等级的标注点 / 全部标注点
    误报率     = 判为高/中风险但未对应任何标注点的条款 / 全部判为高/中风险的条款
    法条可溯源率 = 证据中能解析到 kb_article 主键的条数 / 全部证据条数
    平均时延   = 端到端耗时（秒）

三档并列的原因：单看严格召回会把「判偏一级」和「完全漏检」混在一起，
论文里只报一个数容易失真；分档后能说清误差主要出在等级细分还是识别本身。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(BASE))  # backend/
sys.path.insert(0, BASE)                    # scripts/

from sqlalchemy import select  # noqa: E402

from app.core.security import hash_password  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.biz import BizReviewTask  # noqa: E402
from app.models.sys import SysRole, SysUser, SysUserRole  # noqa: E402
from app.services import review_service  # noqa: E402
from eval_data.contracts import CONTRACTS  # noqa: E402

EVAL_USERNAME = "eval_bot"
OUT_DIR = os.path.join(BASE, "eval_out")
RISK_LEVELS = ("高风险", "中风险", "低风险")
LEVEL_ORDER = {"高风险": 3, "中风险": 2, "低风险": 1}

CSV_DETAIL = "e3_detail_{ts}.csv"
CSV_SUMMARY = "e3_summary_{ts}.csv"
CSV_AGG = "e3_aggregate_{ts}.csv"


# ---------------------------------------------------------------- 用户与环境

def ensure_eval_user() -> SysUser:
    """评测专用账号，避免污染演示账号的业务数据。"""
    with SessionLocal() as db:
        user = db.execute(select(SysUser).where(SysUser.username == EVAL_USERNAME)).scalars().first()
        if user is None:
            user = SysUser(
                username=EVAL_USERNAME,
                password_hash=hash_password("eval_only_2026"),
                real_name="评测机器人",
                company_name="评测集",
                status=1,
            )
            db.add(user)
            db.flush()
            role = db.execute(select(SysRole).where(SysRole.role_code == "INDIVIDUAL")).scalars().first()
            if role is not None:
                db.add(SysUserRole(user_id=user.id, role_id=role.id))
            db.commit()
            db.refresh(user)
            print(f"[init] 已创建评测账号 {EVAL_USERNAME} (id={user.id})")
        else:
            print(f"[init] 复用评测账号 {EVAL_USERNAME} (id={user.id})")
        db.expunge(user)
        return user


# ---------------------------------------------------------------- 锚点匹配

_PUNCT = re.compile(r"[\s，。、；：\"\"''（）()《》〈〉！？!?,.;:%\-—_/\\|·]")


def _norm(s: str) -> str:
    return _PUNCT.sub("", s or "")


def _bigrams(s: str) -> set:
    s = _norm(s)
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def match_score(anchor: str, clause_text: str) -> float:
    """0~1，越大越像同一段文字。三级：精确 / 归一化 / 2-gram 覆盖率。"""
    if not anchor or not clause_text:
        return 0.0
    if anchor in clause_text:
        return 1.0
    na, nc = _norm(anchor), _norm(clause_text)
    if na and na in nc:
        return 0.95
    ga, gc = _bigrams(anchor), _bigrams(clause_text)
    if not ga or not gc:
        return 0.0
    return len(ga & gc) / len(ga)


_CLAUSE_LABEL = re.compile(r"\s*(第[一二三四五六七八九十百千零〇两0-9]{1,6}条)")


def clause_label(clause: Dict[str, Any]) -> str:
    """从 position 取条号：'第三条 · 原文约第233字' -> '第三条'。"""
    match = _CLAUSE_LABEL.match(clause.get("position") or "")
    return match.group(1) if match else ""


def align(clauses: List[Dict[str, Any]], annotations: List[Dict[str, Any]], threshold: float = 0.5):
    """标注点 -> 条款 的多对一映射。

    先按锚点文本匹配；模型改写条款原文导致锚点落空时，退化为按 position 里的条号对齐。
    返回 (标注, 条款, 匹配分, 对齐方式)。
    """
    result = []
    for a in annotations:
        best, best_s = None, 0.0
        for c in clauses:
            s = match_score(a["anchor"], c.get("clause_text") or "")
            if s > best_s:
                best, best_s = c, s
        if best_s >= threshold:
            result.append((a, best, round(best_s, 2), "anchor"))
            continue
        by_pos = next((c for c in clauses if clause_label(c) == a["clause"]), None)
        if by_pos is not None:
            result.append((a, by_pos, round(best_s, 2), "position"))
        else:
            result.append((a, None, round(best_s, 2), ""))
    return result


# ---------------------------------------------------------------- 单份合同

def run_one(contract: Dict[str, Any], user: SysUser, timeout: int, force: bool = False) -> Dict[str, Any]:
    text = contract["text"]
    # submit_task 有 24 小时幂等（同 file_hash 直接复用旧任务），--force 时加盐绕过
    salt = f"#rerun-{time.time_ns()}" if force else ""
    with SessionLocal() as db:
        task = review_service.submit_task(
            db,
            user,
            doc_text=text,
            doc_name=f"{contract['id']}-{contract['title']}.txt",
            our_role=contract.get("our_role", "甲方"),
            focus="",
            doc_type=contract["category"],
            file_hash=review_service.sha256_text(text + salt),
        )
        task_id = task.id
        task_no = task.task_no
    print(f"  -> 已提交 {task_no} (id={task_id})，等待完成…", flush=True)

    finished = review_service.wait_for_task(task_id, timeout=timeout)
    with SessionLocal() as db:
        task = db.get(BizReviewTask, task_id)
        if task is None:
            return {"id": contract["id"], "status": "MISSING", "error": "任务行不存在"}
        status = task.status
        elapsed_s = round((task.elapsed_ms or 0) / 1000.0, 1)
        error = task.error_msg or ""
        if status != "SUCCESS":
            return {"id": contract["id"], "status": status, "error": error, "elapsed_s": elapsed_s}
        report = review_service.build_report(db, task)
    return score_report(contract, report, task_no, elapsed_s, status)


def score_report(
    contract: Dict[str, Any],
    report: Dict[str, Any],
    task_no: str,
    elapsed_s: float,
    status: str = "SUCCESS",
) -> Dict[str, Any]:
    """把报告与人工标注对齐后算分。

    不读写数据库，因此 --realign 可零成本重算：只调整对齐算法或指标口径时，
    不必重新调用模型。
    """
    clauses = report["clauses"]
    anns = contract["annotations"]
    pairs = align(clauses, anns)

    details = []
    strict = adjacent = off = miss = 0
    for a, c, score, matched_by in pairs:
        pred_level = (c.get("risk_level") or "") if c else ""
        if c is None or pred_level not in RISK_LEVELS:
            hit = "miss"
            miss += 1
        elif pred_level == a["level"]:
            hit = "strict"
            strict += 1
        elif abs(LEVEL_ORDER[pred_level] - LEVEL_ORDER[a["level"]]) == 1:
            hit = "adjacent"
            adjacent += 1
        else:
            hit = "level_off"  # 跨级：高判低或低判高
            off += 1
        evs = (c or {}).get("evidences") or []
        details.append({
            "contract_id": contract["id"],
            "category": contract["category"],
            "clause": a["clause"],
            "anchor": a["anchor"],
            "label_level": a["level"],
            "pred_level": pred_level,
            "label_type": a["type"],
            "pred_type": (c or {}).get("risk_type") or "",
            "hit": hit,
            "match_by": matched_by,
            "match_score": score,
            "pred_evidences": len([e for e in evs if e.get("article_id")]),
            "label_laws": "；".join(f"{x[0]}{x[1]}" for x in a.get("laws", [])),
        })

    matched_ids = {c["id"] for _, c, _, _ in pairs if c is not None}
    pred_hm = [c for c in clauses if (c.get("risk_level") or "") in ("高风险", "中风险")]
    fp_clause = [c for c in pred_hm if c["id"] not in matched_ids]

    ev_total = ev_traceable = 0
    for c in clauses:
        for e in (c.get("evidences") or []):
            ev_total += 1
            if e.get("article_id"):
                ev_traceable += 1

    n = len(anns)
    summary = {
        "contract_id": contract["id"],
        "category": contract["category"],
        "title": contract["title"],
        "status": status,
        "clause_count": report["clause_count"],
        "ann_total": n,
        "strict_hit": strict,
        "adjacent_hit": adjacent,
        "level_off": off,
        "miss": miss,
        "recall_strict": round(strict / n, 4) if n else 0,
        "recall_adjacent": round((strict + adjacent) / n, 4) if n else 0,
        "recall_lenient": round((strict + adjacent + off) / n, 4) if n else 0,
        "pred_high_med": len(pred_hm),
        "fp_high_med": len(fp_clause),
        "fp_rate": round(len(fp_clause) / len(pred_hm), 4) if pred_hm else 0,
        "ev_total": ev_total,
        "ev_traceable": ev_traceable,
        "traceable_rate": round(ev_traceable / ev_total, 4) if ev_total else 0,
        "elapsed_s": elapsed_s,
        "guard_status": report["guard_status"],
        "risk_high": report["risk_high"],
        "risk_medium": report["risk_medium"],
        "risk_low": report["risk_low"],
        "fairness_grade": report["fairness_grade"],
        "task_no": task_no,
    }
    print(
        f"  <- {contract['id']} {status} 严格{strict}/{n} 相邻{strict + adjacent}/{n} "
        f"宽松{strict + adjacent + off}/{n} 误报{len(fp_clause)}/{len(pred_hm)} "
        f"时延{elapsed_s}s guard={summary['guard_status']}",
        flush=True,
    )
    return {"summary": summary, "detail": details}


# ---------------------------------------------------------------- CSV

def write_csv(path: str, rows: List[Dict[str, Any]]):
    if not rows:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def append_csv(path: str, rows: List[Dict[str, Any]]):
    if not rows:
        return
    exists = os.path.exists(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        if not exists:
            w.writeheader()
        w.writerows(rows)


def read_csv(path: str) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def latest(pattern: str) -> Optional[str]:
    if not os.path.isdir(OUT_DIR):
        return None
    prefix = pattern.split("{ts}")[0]
    cands = [f for f in os.listdir(OUT_DIR) if f.startswith(prefix) and f.endswith(".csv")]
    if not cands:
        return None
    cands.sort()
    return os.path.join(OUT_DIR, cands[-1])


def aggregate(summary_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    ok = [r for r in summary_rows if r.get("status") == "SUCCESS"]
    if not ok:
        return []

    def num(r, k):
        try:
            return float(r.get(k) or 0)
        except (TypeError, ValueError):
            return 0.0

    def agg(subset: List[Dict[str, Any]], name: str) -> Dict[str, Any]:
        n_ann = sum(num(r, "ann_total") for r in subset)
        strict = sum(num(r, "strict_hit") for r in subset)
        adj = sum(num(r, "adjacent_hit") for r in subset)
        off = sum(num(r, "level_off") for r in subset)
        pred = sum(num(r, "pred_high_med") for r in subset)
        fp = sum(num(r, "fp_high_med") for r in subset)
        ev = sum(num(r, "ev_total") for r in subset)
        evt = sum(num(r, "ev_traceable") for r in subset)
        el = [num(r, "elapsed_s") for r in subset if num(r, "elapsed_s") > 0]
        return {
            "范围": name,
            "合同数": len(subset),
            "标注点": int(n_ann),
            "严格命中": int(strict),
            "相邻命中": int(adj),
            "跨级偏差": int(off),
            "漏检": int(n_ann - strict - adj - off),
            "严格召回率": round(strict / n_ann, 4) if n_ann else 0,
            "相邻召回率": round((strict + adj) / n_ann, 4) if n_ann else 0,
            "宽松召回率": round((strict + adj + off) / n_ann, 4) if n_ann else 0,
            "判为高风险条款": int(pred),
            "误报条款": int(fp),
            "误报率": round(fp / pred, 4) if pred else 0,
            "证据条数": int(ev),
            "可溯源条数": int(evt),
            "法条可溯源率": round(evt / ev, 4) if ev else 0,
            "平均时延秒": round(sum(el) / len(el), 1) if el else 0,
            "最大时延秒": round(max(el), 1) if el else 0,
        }

    rows = [agg(ok, "全部")]
    for cat in ("买卖", "租赁", "劳动", "借款"):
        sub = [r for r in ok if r.get("category") == cat]
        if sub:
            rows.append(agg(sub, cat))
    return rows


def print_agg(rows: List[Dict[str, Any]]):
    if not rows:
        print("无可用结果")
        return
    print("\n" + "=" * 104)
    print(f"{'范围':6s}{'合同':>4s}{'标注':>5s}{'严格召回':>10s}{'相邻召回':>10s}{'宽松召回':>10s}{'误报率':>9s}{'可溯源':>9s}{'均时延':>8s}")
    print("-" * 104)
    for r in rows:
        print(
            f"{r['范围']:6s}{r['合同数']:>4d}{r['标注点']:>5d}"
            f"{r['严格召回率']:>10.1%}{r['相邻召回率']:>10.1%}{r['宽松召回率']:>10.1%}"
            f"{r['误报率']:>9.1%}{r['法条可溯源率']:>9.1%}{r['平均时延秒']:>7.1f}s"
        )
    print("=" * 104)


# ---------------------------------------------------------------- 主流程

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", default=None, help="只跑指定合同 ID")
    ap.add_argument("--force", action="store_true", help="忽略已有结果重跑")
    ap.add_argument("--timeout", type=int, default=300, help="单份合同等待秒数")
    ap.add_argument("--summary", action="store_true", help="只用已有 CSV 重算汇总")
    ap.add_argument("--realign", action="store_true", help="不调用模型，用数据库已有报告按新对齐规则重算")
    ap.add_argument("--match-threshold", type=float, default=0.5)
    args = ap.parse_args()

    if args.summary:
        sp = latest(CSV_SUMMARY)
        if not sp:
            print("找不到汇总 CSV，先跑一次评测")
            return 1
        rows = read_csv(sp)
        print(f"基于 {os.path.basename(sp)} 重算（{len(rows)} 份）")
        agg = aggregate(rows)
        print_agg(agg)
        write_csv(os.path.join(OUT_DIR, f"e3_aggregate_{time.strftime('%Y%m%d_%H%M')}.csv"), agg)
        return 0

    if args.realign:
        sp = latest(CSV_SUMMARY)
        if not sp:
            print("找不到汇总 CSV，先跑一次评测")
            return 1
        rows = read_csv(sp)
        by_id = {c["id"]: c for c in CONTRACTS}
        ts = time.strftime("%Y%m%d_%H%M")
        summary_path = os.path.join(OUT_DIR, CSV_SUMMARY.format(ts=ts))
        detail_path = os.path.join(OUT_DIR, CSV_DETAIL.format(ts=ts))
        new_s: List[Dict[str, Any]] = []
        new_d: List[Dict[str, Any]] = []
        for row in rows:
            cid = row.get("contract_id") or ""
            contract = by_id.get(cid)
            if contract is None or row.get("status") != "SUCCESS":
                continue
            with SessionLocal() as db:
                task = db.execute(
                    select(BizReviewTask).where(BizReviewTask.task_no == row.get("task_no"))
                ).scalars().first()
                if task is None:
                    print(f"  !! {cid} 任务 {row.get('task_no')} 不存在，跳过")
                    continue
                report = review_service.build_report(db, task)
            out = score_report(
                contract, report, row.get("task_no") or "",
                float(row.get("elapsed_s") or 0), row.get("status") or "SUCCESS",
            )
            new_s.append(out["summary"])
            new_d.extend(out["detail"])
        write_csv(summary_path, new_s)
        write_csv(detail_path, new_d)
        agg = aggregate(new_s)
        write_csv(os.path.join(OUT_DIR, f"e3_aggregate_{ts}.csv"), agg)
        print_agg(agg)
        print(f"\n重算完成（未调用模型）：{len(new_s)} 份，结果写入 {os.path.basename(summary_path)}")
        return 0

    targets = CONTRACTS
    if args.only:
        ids = {x.upper() for x in args.only}
        targets = [c for c in CONTRACTS if c["id"].upper() in ids]
        if not targets:
            print("--only 未匹配到合同 ID")
            return 1

    user = ensure_eval_user()

    ts = time.strftime("%Y%m%d_%H%M")
    detail_path = os.path.join(OUT_DIR, CSV_DETAIL.format(ts=ts))
    summary_path = os.path.join(OUT_DIR, CSV_SUMMARY.format(ts=ts))

    # 断点续跑：若存在历史汇总，先并入本次，避免重复调用
    prev_rows: List[Dict[str, Any]] = []
    prev_detail: List[Dict[str, Any]] = []
    if not args.force:
        sp, dp = latest(CSV_SUMMARY), latest(CSV_DETAIL)
        if sp and dp and not args.only:
            prev_rows = read_csv(sp)
            prev_detail = read_csv(dp)
            done = {r["contract_id"] for r in prev_rows if r.get("status") == "SUCCESS"}
            if done:
                print(f"[resume] 已完成的合同将跳过：{','.join(sorted(done))}")

    done_ids = {r["contract_id"] for r in prev_rows if r.get("status") == "SUCCESS"} if not args.force else set()
    summary_rows: List[Dict[str, Any]] = []
    detail_rows: List[Dict[str, Any]] = []

    t0 = time.time()
    for c in targets:
        if c["id"] in done_ids and not args.force:
            continue
        print(f"[{c['id']}] {c['category']} {c['title']}（{len(c['annotations'])} 个标注点）", flush=True)
        try:
            out = run_one(c, user, timeout=args.timeout, force=args.force)
        except Exception as exc:  # noqa: BLE001
            print(f"  !! 异常：{type(exc).__name__}: {exc}", flush=True)
            summary_rows.append({
                "contract_id": c["id"], "category": c["category"], "title": c["title"],
                "status": "ERROR", "error": f"{type(exc).__name__}: {exc}",
            })
            continue
        if "summary" in out:
            summary_rows.append(out["summary"])
            detail_rows.extend(out["detail"])
            # 每份立即落盘，防止中途失败丢数据
            append_csv(summary_path, [out["summary"]])
            append_csv(detail_path, out["detail"])
        else:
            summary_rows.append(out)

    # 合并历史
    all_summary = prev_rows + summary_rows
    # 去重：同合同取最后一次
    dedup: Dict[str, Dict[str, Any]] = {}
    for r in all_summary:
        dedup[r["contract_id"]] = r
    all_summary = [dedup[k] for k in sorted(dedup)]

    if summary_rows:
        # 重写为合并后的完整结果（保持文件名一致）
        write_csv(summary_path, all_summary)
        merged_detail = prev_detail + detail_rows
        if merged_detail:
            write_csv(detail_path, merged_detail)

    agg = aggregate(all_summary)
    if agg:
        write_csv(os.path.join(OUT_DIR, f"e3_aggregate_{ts}.csv"), agg)
    print_agg(agg)

    cost = time.time() - t0
    failed = [r["contract_id"] for r in all_summary if r.get("status") != "SUCCESS"]
    print(f"\n本次耗时 {cost:.0f}s；结果：{os.path.basename(summary_path)}、{os.path.basename(detail_path)}")
    if failed:
        print(f"未成功：{','.join(failed)}（可用 --only 单独重跑）")
    return 0 if not failed else 2


if __name__ == "__main__":
    raise SystemExit(main())
