"""批量把本地知识库目录导入 Chroma。

用途
----
1. 成员三要验证检索时，先跑这个脚本，把 `knowledge_base/sample` 灌进向量库；
2. 演示/答辩前预热，不用手点页面上传；
3. 排查入库问题时可以单文件重跑。

用法（**在仓库根目录执行**）::

    # 默认导入 knowledge_base/sample 下的 .md/.txt
    python -m backend.scripts.ingest_kb

    # 指定目录与后缀
    python -m backend.scripts.ingest_kb --dir knowledge_base/sample --pattern "*.md"

    # 强制重建（内容没变也重新向量化）
    python -m backend.scripts.ingest_kb --force

注意：脚本读的是 `KB_*` 环境变量，与后端进程完全一致；
如果后端在跑，它会读到同一个 manifest 和 Chroma 目录，不需要重启。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

#: backend/scripts/ingest_kb.py → 仓库根目录
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.kb.config import get_kb_config, reset_kb_config  # noqa: E402
from backend.app.kb.pipeline import IngestPipeline  # noqa: E402


def _iter_files(directory: Path, pattern: str) -> list[Path]:
    files = sorted(path for path in directory.glob(pattern) if path.is_file())
    # 按配置的后缀白名单再过滤一次，避免把 README 里的图片也扫进来
    allowed = set(get_kb_config().allowed_ext)
    return [path for path in files if path.suffix.lower() in allowed]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="批量导入知识库文档到 Chroma")
    parser.add_argument("--dir", default="knowledge_base/sample", help="文档目录（相对仓库根）")
    parser.add_argument("--pattern", default="*", help="glob 模式，默认 *")
    parser.add_argument("--force", action="store_true", help="内容未变也重新入库")
    args = parser.parse_args(argv)

    reset_kb_config()
    cfg = get_kb_config()
    directory = Path(args.dir)
    if not directory.is_absolute():
        directory = REPO_ROOT / directory
    if not directory.is_dir():
        print(f"[失败] 目录不存在：{directory}")
        return 2

    files = _iter_files(directory, args.pattern)
    if not files:
        print(f"[提示] {directory} 下没有可导入的文档（后缀白名单：{', '.join(cfg.allowed_ext)}）")
        return 0

    print(f"数据目录：{cfg.data_dir}")
    print(f"集合：{cfg.collection}    向量化：{cfg.embedding_provider}")
    print(f"待导入：{len(files)} 个文件\n")

    pipeline = IngestPipeline(cfg)
    failed = 0
    for path in files:
        data = path.read_bytes()
        try:
            record, duplicate = pipeline.prepare_upload(
                filename=path.name, data=data, overwrite=args.force
            )
        except Exception as exc:  # noqa: BLE001 - 单文件失败不应该中断整批
            print(f"  ✗ {path.name}: {exc}")
            failed += 1
            continue

        if duplicate and not args.force:
            print(f"  = {path.name}: 已是最新（{record.chunk_count} 块），跳过")
            continue

        record = pipeline.ingest(record.doc_id, data=data)
        if record.status.value == "ready":
            print(f"  ✓ {path.name}: {record.chunk_count} 块 / {record.elapsed_ms} ms")
        else:
            message = record.error.message if record.error else "未知错误"
            print(f"  ✗ {path.name}: {message}")
            failed += 1

    stats = pipeline.stats()
    print(
        f"\n完成：ready={stats.documents.get('ready', 0)} failed={stats.documents.get('failed', 0)} "
        f"向量总数={stats.chunks_in_store}"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
