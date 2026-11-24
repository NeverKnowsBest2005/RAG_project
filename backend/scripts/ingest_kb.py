from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.kb.config import get_kb_config, reset_kb_config  # noqa: E402
from backend.app.kb.pipeline import IngestPipeline  # noqa: E402


def _iter_files(directory: Path, pattern: str) -> list[Path]:
    allowed = set(get_kb_config().allowed_ext)
    return [
        path
        for path in sorted(directory.glob(pattern))
        if path.is_file() and path.suffix.lower() in allowed
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="批量导入知识库文档到 Chroma")
    parser.add_argument("--dir", default="knowledge_base/sample")
    parser.add_argument("--pattern", default="*")
    parser.add_argument("--force", action="store_true")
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
        print(f"[提示] {directory} 下没有可导入的文档")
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
        except Exception as exc:  # noqa: BLE001
            print(f"  x {path.name}: {exc}")
            failed += 1
            continue

        if duplicate and not args.force:
            print(f"  = {path.name}: 已是最新（{record.chunk_count} 块），跳过")
            continue

        record = pipeline.ingest(record.doc_id, data=data)
        if record.status.value == "ready":
            print(f"  + {path.name}: {record.chunk_count} 块 / {record.elapsed_ms} ms")
        else:
            message = record.error.message if record.error else "未知错误"
            print(f"  x {path.name}: {message}")
            failed += 1

    stats = pipeline.stats()
    print(
        f"\n完成：ready={stats.documents.get('ready', 0)} failed={stats.documents.get('failed', 0)} "
        f"向量总数={stats.chunks_in_store}"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
