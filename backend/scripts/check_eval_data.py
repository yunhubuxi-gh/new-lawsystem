# -*- coding: utf-8 -*-
"""标注集自检：anchor 必须能在正文中定位，条号必须存在。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from eval_data.contracts import CONTRACTS, stats  # noqa: E402


def main() -> int:
    st = stats()
    print("合同数", st["contracts"], "| 标注点", st["annotations"])
    print("按类别", st["by_category"])
    print("按等级", st["by_level"])

    bad = 0
    for c in CONTRACTS:
        text = c["text"]
        if len(text) < 300:
            print(f"[短文本] {c['id']} 仅 {len(text)} 字")
            bad += 1
        for a in c["annotations"]:
            if a["anchor"] not in text:
                print(f"[锚点缺失] {c['id']} {a['clause']} -> {a['anchor']}")
                bad += 1
            if a["clause"] not in text:
                print(f"[条号缺失] {c['id']} {a['clause']}")
                bad += 1
            if a["level"] not in ("高风险", "中风险", "低风险"):
                print(f"[等级非法] {c['id']} {a['level']}")
                bad += 1
        print(f"{c['id']} {c['category']:4s} {len(text):5d}字 {len(c['annotations']):2d}点  {c['title']}")

    print("\n自检结果:", "全部通过" if bad == 0 else f"{bad} 处问题")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
