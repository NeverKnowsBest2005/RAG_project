"""检索模块自检：`python -m retrieval.selfcheck`

覆盖两类问题：
1. **契约**：返回结构、已废止过滤、source_path / start_line 真实性、确定性；
2. **路径健壮性**：cwd 无关、`kb_dir=None`、`KB_DIR` 环境变量、目录不存在。

最后一项是回归重点 —— 这几条曾经全部踩过（见 docs/给成员四-检查结果.md）。
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import retrieval.searcher as searcher
from retrieval.loader import REPO_ROOT, resolve_kb_dir
from retrieval.searcher import reset_cache, search

PASS = "PASS"
FAIL = "FAIL"

_failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(f"  [{PASS if condition else FAIL}] {name}" + (f"  —— {detail}" if detail and not condition else ""))
    if not condition:
        _failures.append(name)


def main() -> int:
    print("=" * 64)
    print(" 检索模块自检")
    print(f" 仓库根目录：{REPO_ROOT}")
    print("=" * 64)

    reset_cache()

    # ---------------- 一、基本能力 ----------------
    print("\n[1] 基本检索")
    result = search("员工累计工作满 1 年不满 10 年的，带薪年假是几天？", 5)
    hits = result["hits"]
    check("能返回结果", len(hits) > 0, f"hits={len(hits)}")
    check("首条是员工手册", bool(hits) and hits[0]["doc_name"].startswith("01-"),
          hits[0]["doc_name"] if hits else "(空)")
    check("命中『5 个工作日』", any("5 个工作日" in h["text"] for h in hits))
    check("返回结构含 4 个键", set(result) == {"query", "top_k", "hits", "elapsed_ms"})

    # ---------------- 二、契约 ----------------
    print("\n[2] 契约")
    expected_fields = {"chunk_id", "doc_name", "chunk_index", "score", "text", "source_path", "start_line"}
    check("hit 字段正好 7 个", bool(hits) and set(hits[0]) == expected_fields,
          str(sorted(hits[0]) if hits else []))
    check("按 score 降序", [h["score"] for h in hits] == sorted((h["score"] for h in hits), reverse=True))

    deprecated = [h["doc_name"] for h in search("员工带薪年假有几天", 10)["hits"] if "2021版" in h["doc_name"]]
    check("已废止文档不出现在结果里", not deprecated, str(deprecated))

    bad_source = [h["doc_name"] for h in hits if not (REPO_ROOT / h["source_path"]).is_file()]
    check("source_path 指向的文件真实存在", not bad_source, str(bad_source))

    bad_line = []
    for h in hits:
        lines = (REPO_ROOT / h["source_path"]).read_text(encoding="utf-8-sig").splitlines()
        first = h["text"].strip().splitlines()[0].strip()[:20]
        window = "\n".join(lines[max(0, h["start_line"] - 2) : h["start_line"] + 6])
        if first not in window:
            bad_line.append((h["doc_name"], h["start_line"]))
    check("start_line 指向真实内容", not bad_line, str(bad_line))

    again = [h["chunk_id"] for h in search("年假", 5)["hits"]]
    twice = [h["chunk_id"] for h in search("年假", 5)["hits"]]
    check("chunk_id 确定性", again == twice)

    # ---------------- 三、路径健壮性（回归重点）----------------
    print("\n[3] 路径健壮性")

    # D0：与进程 cwd 无关
    original_cwd = Path.cwd()
    hits_cwd: list = []
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.chdir(tmp)
            reset_cache()
            hits_cwd = search("员工带薪年假有几天", 3)["hits"]
        finally:
            # 必须先切回来再退出 with：Windows 下 cwd 被占用时临时目录删不掉
            os.chdir(original_cwd)
            reset_cache()
    check("默认目录与进程 cwd 无关（D0）", len(hits_cwd) > 0,
          f"在临时目录下 cwd 调用返回 {len(hits_cwd)} 条")

    # D2：kb_dir=None 等价于省略
    reset_cache()
    none_hits = search("员工带薪年假有几天", 3, kb_dir=None)["hits"]
    check("kb_dir=None 不会静默返回空（D2）", len(none_hits) > 0, f"返回 {len(none_hits)} 条")

    # D3：KB_DIR 环境变量生效
    old_env = os.environ.get("KB_DIR")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["KB_DIR"] = tmp
            reset_cache()
            hits_env = search("员工带薪年假有几天", 3)["hits"]
            check("KB_DIR 环境变量生效（D3）", len(hits_env) == 0,
                  f"空目录仍返回 {len(hits_env)} 条，说明没读环境变量")
    finally:
        if old_env is None:
            os.environ.pop("KB_DIR", None)
        else:
            os.environ["KB_DIR"] = old_env
        reset_cache()

    # D1：source_path 跟随 kb_dir
    with tempfile.TemporaryDirectory() as tmp:
        source_doc = REPO_ROOT / "docs" / "knowledge_base" / "sample" / "01-员工手册-2024版.md"
        target = Path(tmp) / "01-员工手册-2024版.md"
        target.write_text(source_doc.read_text(encoding="utf-8-sig"), encoding="utf-8")
        reset_cache()
        custom = search("员工带薪年假有几天", 3, kb_dir=tmp)["hits"]
        # 临时目录在仓库外，source_path 会退回绝对路径；这里比"解析后是否指向真实文件"
        ok_path = bool(custom) and all(
            Path(h["source_path"]).resolve() == target.resolve() for h in custom
        )
        check("source_path 跟随 kb_dir（D1）", ok_path,
              custom[0]["source_path"] if custom else "(空)")
        reset_cache()

    # 目录不存在：返回空 + 不崩
    reset_cache()
    try:
        missing = search("任何问题", 3, kb_dir=str(REPO_ROOT / "_not_exists_"))
        check("kb_dir 不存在时返回空而不抛异常", missing["hits"] == [])
    except Exception as exc:  # noqa: BLE001
        check("kb_dir 不存在时返回空而不抛异常", False, f"{type(exc).__name__}: {exc}")
    reset_cache()

    print("\n" + "=" * 64)
    if _failures:
        print(f" 结果：{len(_failures)} 项未通过 -> {_failures}")
        return 1
    print(" 结果：全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
