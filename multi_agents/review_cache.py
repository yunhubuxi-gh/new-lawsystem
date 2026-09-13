# -*- coding: utf-8 -*-
"""
合同审查结果缓存（相同合同直接返回缓存报告，不重复调用LLM，节省token与耗时）
================================================================
- 键：sha256(缓存逻辑版本 + 我方角色 + 合同全文)；审查逻辑/提示词变更时递增
  config.REVIEW_CACHE_VERSION，旧缓存自动失效；
- 存储：data/review_cache/<hash>.json（一份合同一个JSON文件，含存入时间戳）；
- 过期：读取时惰性校验 TTL（config.REVIEW_CACHE_TTL_HOURS，默认24小时），过期即删并视为未命中；
- 清理：scripts/clear_review_cache.py（默认只清过期，--all 全清）；
- 不影响既有日志：命中/写入均记录到 data/contract_review.log；开关关闭时零参与。
"""
import hashlib
import json
import time
from typing import Optional

import config


def cache_key(contract_text: str, our_role: str) -> str:
    h = hashlib.sha256(
        f"{config.REVIEW_CACHE_VERSION}|{our_role}|{contract_text}".encode("utf-8")
    ).hexdigest()[:32]
    return h


def _path(key: str):
    return config.REVIEW_CACHE_DIR / f"{key}.json"


def load(key: str) -> Optional[dict]:
    """命中返回 {"data":报告dict, "guard":Guard校验dict}；未命中/过期/关闭返回 None"""
    if not config.REVIEW_CACHE_ENABLED:
        return None
    p = _path(key)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        ts = float(data.get("ts", 0))
        if time.time() - ts > config.REVIEW_CACHE_TTL_HOURS * 3600:
            p.unlink(missing_ok=True)  # 过期惰性删除
            _log(f"[缓存过期] {key} 已超过{config.REVIEW_CACHE_TTL_HOURS}小时，删除并重新审查")
            return None
        _log(f"[缓存命中] {key} 直接返回缓存报告（不调用LLM）")
        return data
    except Exception as e:
        _log(f"[缓存读取失败] {key}: {e}（视为未命中）")
        return None


def save(key: str, data: dict, guard: dict) -> None:
    if not config.REVIEW_CACHE_ENABLED:
        return
    try:
        config.REVIEW_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _path(key).write_text(
            json.dumps({"ts": time.time(), "data": data, "guard": guard},
                       ensure_ascii=False), encoding="utf-8")
        _log(f"[缓存写入] {key} 已缓存本次审查报告（TTL {config.REVIEW_CACHE_TTL_HOURS}小时）")
    except Exception as e:
        _log(f"[缓存写入失败] {key}: {e}（不影响审查结果）")


def clear(clear_all: bool = False) -> tuple:
    """清理缓存：默认只删已过期文件；clear_all=True 全部删除。返回 (删除数, 总数)"""
    d = config.REVIEW_CACHE_DIR
    if not d.exists():
        return 0, 0
    files = list(d.glob("*.json"))
    removed = 0
    for p in files:
        if not clear_all:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if time.time() - float(data.get("ts", 0)) <= config.REVIEW_CACHE_TTL_HOURS * 3600:
                    continue  # 未过期，保留
            except Exception:
                pass  # 损坏文件直接删
        p.unlink(missing_ok=True)
        removed += 1
    return removed, len(files)


def _log(msg: str) -> None:
    """缓存动作记录到 contract_review.log（与检索日志同一处，不新开日志体系）"""
    try:
        from multi_agents.contract_review import _debug_log
        _debug_log(msg)
    except Exception:
        try:
            print(msg)
        except Exception:
            pass
