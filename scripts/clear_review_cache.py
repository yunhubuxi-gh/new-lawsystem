# -*- coding: utf-8 -*-
"""
审查结果缓存清理工具
用法：
  python scripts/clear_review_cache.py            # 只清已过期（超过 REVIEW_CACHE_TTL_HOURS）的缓存
  python scripts/clear_review_cache.py --all      # 清空全部缓存
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from multi_agents import review_cache


def main():
    clear_all = "--all" in sys.argv
    removed, total = review_cache.clear(clear_all=clear_all)
    mode = "全部清空" if clear_all else "清理已过期"
    print(f"缓存{mode}完成：删除 {removed} / 共 {total} 个缓存文件"
          f"（目录：{config.REVIEW_CACHE_DIR}，TTL {config.REVIEW_CACHE_TTL_HOURS} 小时）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
