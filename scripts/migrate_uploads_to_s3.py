"""把本地 data/uploads 中的存量对象迁移到当前对象存储（S2-04 收尾）。

适用场景：既有部署一直使用 ``STORAGE_BACKEND=local``，切换到 ``s3``（MinIO）
后需要把旧文档原文件一并搬进 bucket，否则旧文档下载/重索引会失败。

用法（需先在环境变量或 .env 中配置 STORAGE_BACKEND=s3 及 S3_*）：
    python scripts/migrate_uploads_to_s3.py --dry-run
    python scripts/migrate_uploads_to_s3.py
    python scripts/migrate_uploads_to_s3.py --uploads-dir data/uploads --prefix ""

key 布局与 backend/app/object_store.py 保持一致：``{相对路径}``，即
``{doc_id}/original.{ext}``。重复执行会覆盖同名对象，结果幂等。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))

from app import config, object_store  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="本地 uploads → S3/MinIO 迁移")
    parser.add_argument(
        "--uploads-dir",
        default=str(REPO_ROOT / "data" / "uploads"),
        help="本地 uploads 根目录，默认 data/uploads",
    )
    parser.add_argument("--prefix", default="", help="写入对象键前缀（默认空）")
    parser.add_argument("--dry-run", action="store_true", help="只列出待迁移文件，不写对象存储")
    args = parser.parse_args(argv)

    cfg = config.build_platform_settings()
    if cfg.storage_backend != "s3":
        print("[错误] 当前 STORAGE_BACKEND 不是 s3；请先配置 STORAGE_BACKEND=s3 及 S3_*")
        return 2

    root = Path(args.uploads_dir)
    if not root.is_dir():
        print(f"[错误] uploads 目录不存在：{root}")
        return 2

    files = [p for p in sorted(root.rglob("*")) if p.is_file()]
    if not files:
        print(f"[跳过] {root} 下没有文件")
        return 0

    storage = object_store.get_storage()
    prefix = args.prefix.strip("/")
    total = 0
    for path in files:
        rel = path.relative_to(root).as_posix()
        key = f"{prefix}/{rel}" if prefix else rel
        total += 1
        if args.dry_run:
            print(f"[预览] {key} ← {path}")
            continue
        stat = storage.put_file(key, path)
        print(f"[迁移] {key} ({stat.size} bytes)")
    print(f"\n完成：{'预览' if args.dry_run else '已迁移'} {total} 个对象")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
