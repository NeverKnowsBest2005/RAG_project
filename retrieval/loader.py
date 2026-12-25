"""知识库读取：目录解析、front matter 解析、文档加载。

这一层的核心职责是**把"知识库在哪"这件事说清楚**。

踩过的坑（见 `docs/给成员四-检查结果.md` D0/D3）：
默认目录写成相对路径，而后端进程的工作目录是 `backend`，
于是 `docs/knowledge_base/sample` 解析不到，`load_kb()` 静默返回空字典，
表现为"服务一切正常，但任何问题都答'知识库中暂无相关信息'"。

因此这里定死两条规则：
1. 相对路径一律按**仓库根目录**解析，不依赖进程 cwd；
2. 目录不存在时**必须打日志**，不许静默返回空。
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

logger = logging.getLogger(__name__)

#: retrieval/ 的上一层就是仓库根目录
REPO_ROOT = Path(__file__).resolve().parents[1]

#: 默认知识库目录（相对仓库根）
DEFAULT_KB_DIR = "docs/knowledge_base/sample"

#: 支持的文档后缀
SUPPORTED_SUFFIXES = {".md", ".txt"}

_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def resolve_kb_dir(kb_dir: str | Path | None = None) -> Path:
    """把 `kb_dir` 解析成绝对路径。

    优先级：**显式参数 > 环境变量 `KB_DIR` > 默认 `docs/knowledge_base/sample`**。
    相对路径按仓库根解析，而不是当前工作目录。
    """
    if isinstance(kb_dir, str) and not kb_dir.strip():
        kb_dir = None
    if kb_dir is None:
        kb_dir = os.environ.get("KB_DIR") or DEFAULT_KB_DIR

    path = Path(kb_dir).expanduser()
    if not path.is_absolute():
        path = REPO_ROOT / path
    return path.resolve()


def repo_relative(path: Path) -> str:
    """转成仓库相对路径（正斜杠）。不在仓库内时退回绝对路径。"""
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return resolved.as_posix()


def doc_status(text: str) -> str:
    """从 YAML front matter 里读文档状态，缺省 `active`。"""
    match = _FRONT_MATTER.match(text.lstrip("\ufeff"))
    if not match:
        return "active"
    found = re.search(r"^status:\s*(\S+)", match.group(1), re.MULTILINE)
    return found.group(1).strip().lower() if found else "active"


def load_documents(kb_dir: str | Path | None = None) -> dict[str, tuple[str, str]]:
    """加载知识库，返回 `{文件名: (原文, 仓库相对路径)}`。

    第二个元素是该文档的 `source_path`，由**实际目录**计算而不是硬编码 ——
    这样换知识库目录时引用依然指向正确的位置（修 D1）。
    """
    directory = resolve_kb_dir(kb_dir)

    if not directory.is_dir():
        logger.warning(
            "知识库目录不存在：%s（索引会是空的，所有提问都会走兜底话术）", directory
        )
        return {}

    documents: dict[str, tuple[str, str]] = {}
    for entry in sorted(directory.iterdir()):
        if not entry.is_file() or entry.suffix.lower() not in SUPPORTED_SUFFIXES:
            continue
        try:
            # utf-8-sig：吃掉 Windows 编辑器写入的 BOM，否则首片段的 start_line 会偏
            text = entry.read_text(encoding="utf-8-sig")
        except OSError:
            logger.exception("读取知识库文档失败：%s", entry)
            continue
        documents[entry.name] = (text, repo_relative(entry))

    if not documents:
        logger.warning("知识库目录里没有 .md/.txt 文档：%s", directory)
    return documents


def load_kb(kb_dir: str | Path | None = None) -> dict[str, str]:
    """兼容旧接口：只返回 `{文件名: 原文}`。"""
    return {name: text for name, (text, _source) in load_documents(kb_dir).items()}
