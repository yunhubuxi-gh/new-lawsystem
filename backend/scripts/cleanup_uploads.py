# -*- coding: utf-8 -*-
"""清理 historical 上传孤儿文件（T1）。

设计：
- 扫描 UPLOAD_DIR 下所有文件，与 biz_review_task.file_path 集合比对；
- 不在任务表中的文件 = 孤儿 → 可删除；
- 默认 dry-run 只打印清单，加 --apply 才真删；
- --days N 只处理 N 天前修改的文件（默认 0 = 全部）。

用法：
    python -m scripts.cleanup_uploads            # dry-run，打印清单
    python -m scripts.cleanup_uploads --apply    # 真删（请先核对 dry-run 输出）
    python -m scripts.cleanup_uploads --days 7 --apply
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import select

# 允许从项目根或 backend/ 直接运行
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.biz import BizReviewTask  # noqa: E402


def _referenced_paths(db) -> set[str]:
    rows = db.execute(select(BizReviewTask.file_path)).scalars().all()
    return {str(p).replace("\\", "/").lower() for p in rows if p}


def main() -> int:
    parser = argparse.ArgumentParser(description="清理上传目录中的孤儿文件")
    parser.add_argument("--apply", action="store_true", help="真正删除（默认只预览）")
    parser.add_argument("--days", type=int, default=0, help="只处理 N 天前的文件（默认 0=全部）")
    args = parser.parse_args()

    root = Path(settings.UPLOAD_DIR)
    if not root.exists():
        print(f"上传目录不存在：{root}")
        return 0

    db = SessionLocal()
    try:
        referenced = _referenced_paths(db)
    finally:
        db.close()

    cutoff = datetime.now() - timedelta(days=args.days) if args.days > 0 else None
    orphans: list[Path] = []
    kept = 0
    for f in root.rglob("*"):
        if not f.is_file():
            continue
        norm = str(f.resolve()).replace("\\", "/").lower()
        if norm in referenced:
            kept += 1
            continue
        if cutoff and datetime.fromtimestamp(f.stat().st_mtime) > cutoff:
            continue
        orphans.append(f)

    print(f"扫描目录：{root}")
    print(f"任务表引用中：{kept} 个 | 孤儿文件：{len(orphans)} 个")
    print(f"模式：{'APPLY（真删）' if args.apply else 'DRY-RUN（只预览）'}")
    for f in orphans[:30]:
        print(f"  - {f.relative_to(root)}")
    if len(orphans) > 30:
        print(f"  ... 另有 {len(orphans) - 30} 个未列出")

    if not args.apply:
        print("\n这是预览。确认无误后加 --apply 执行删除。")
        return 0

    deleted = 0
    for f in orphans:
        try:
            f.unlink()
            deleted += 1
        except OSError as e:
            print(f"  删除失败：{f} - {e}", file=sys.stderr)
    print(f"\n已删除 {deleted} / {len(orphans)} 个孤儿文件。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
