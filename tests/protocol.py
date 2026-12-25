"""接口契约的可执行定义。

本模块是 `docs/接口规范.md` 的代码版本，是全组唯一的"事实来源"：
    * 事件名、错误码、上限值都定义在这里
    * 测试用它来解析和校验 SSE 流
    * 成员二/三/五 可以直接 import 这里的常量，避免各写各的字符串

只使用 Python 标准库，不需要任何第三方依赖。
"""

from __future__ import annotations

import http.client
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

# =============================================================================
# 一、契约常量
# =============================================================================

#: 契约版本。v1.1 吸收了成员二实现里的 LLM_AUTH_ERROR / LLM_RATE_LIMIT
#: 与心跳帧要求；事件名与字段保持 v1.0 不变（向后兼容）。
CONTRACT_VERSION = "1.1"

SSE_CONTENT_TYPE = "text/event-stream"
JSON_CONTENT_TYPE = "application/json"

#: 问题长度上限（按 Unicode 字符计）
QUESTION_MAX_LEN = 2000

#: 检索条数默认值与上限
TOP_K_DEFAULT = 5
TOP_K_MAX = 20

#: 单轮问答最多调用工具次数
MAX_TOOL_ITERATIONS = 3

#: 无答案兜底话术的固定前缀 —— 测试靠它判定"有没有编造"
EMPTY_KB_MARKER = "知识库中暂无相关信息"

#: SSE 事件类型
EV_START = "start"
EV_TOKEN = "token"
EV_TOOL_CALL = "tool_call"
EV_TOOL_RESULT = "tool_result"
EV_CITATION = "citation"
EV_ERROR = "error"
EV_DONE = "done"

EVENT_TYPES = (
    EV_START,
    EV_TOKEN,
    EV_TOOL_CALL,
    EV_TOOL_RESULT,
    EV_CITATION,
    EV_ERROR,
    EV_DONE,
)

#: 开流之前返回的错误（走 HTTP 状态码 + JSON body）
PRE_STREAM_ERRORS = {"EMPTY_QUESTION", "QUESTION_TOO_LONG", "INVALID_PARAMS"}

#: 开流之后发出的错误（走 SSE error 事件）
STREAM_ERRORS = {
    "LLM_AUTH_ERROR",
    "LLM_RATE_LIMIT",
    "LLM_TIMEOUT",
    "LLM_UPSTREAM_ERROR",
    "TOOL_ARG_INVALID",
    "UNKNOWN_TOOL",
    "MAX_TOOL_ITERATIONS",
    "RETRIEVAL_ERROR",
    "STREAM_ABORTED",
}

#: 哪些错误是致命的（发完就结束，不再有 token）
FATAL_ERRORS = {
    "LLM_AUTH_ERROR",
    "LLM_RATE_LIMIT",
    "LLM_TIMEOUT",
    "LLM_UPSTREAM_ERROR",
    "STREAM_ABORTED",
    "EMPTY_QUESTION",
    "QUESTION_TOO_LONG",
    "INVALID_PARAMS",
}

#: 哪些错误可以恢复（Agent 应继续给出兜底答案）
NON_FATAL_ERRORS = {"TOOL_ARG_INVALID", "UNKNOWN_TOOL", "MAX_TOOL_ITERATIONS", "RETRIEVAL_ERROR"}

ALL_ERROR_CODES = PRE_STREAM_ERRORS | STREAM_ERRORS

#: 开流前错误对应的 HTTP 状态码
ERROR_HTTP_STATUS = {
    "EMPTY_QUESTION": 400,
    "QUESTION_TOO_LONG": 400,
    "INVALID_PARAMS": 400,
    "LLM_AUTH_ERROR": 502,
    "LLM_RATE_LIMIT": 429,
    "LLM_TIMEOUT": 504,
    "LLM_UPSTREAM_ERROR": 502,
}

#: 心跳帧：空闲超过这个秒数，服务端必须发一帧 SSE 注释（`: ping`），
#: 否则中间的代理会把「长时间静默」判成断流。
HEARTBEAT_INTERVAL_SEC = 15.0

#: 引用标记 [1] [2]
_REF_MARK_RE = re.compile(r"\[(\d+)\]")

#: 不该出现在任何面向用户的文本里的敏感模式
_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9]{8,}"),
    re.compile(r"(?i)api[_-]?key\s*[:=]\s*\S+"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9\-._~+/]{10,}"),
    re.compile(r"Traceback \(most recent call last\)"),
    re.compile(r"[A-Za-z]:\\\\?Users\\\\?"),
    re.compile(r"127\.0\.0\.1:\d{4,5}"),
    re.compile(r"(?i)localhost:\d{4,5}"),
)


# =============================================================================
# 二、路径与知识库
# =============================================================================

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
FIXTURES_DIR = TESTS_DIR / "fixtures"

#: 知识库唯一事实来源。产品示例库、检索模块、测试基线**共用这一份**，
#: 避免"产品放一份、测试放一份"然后两边慢慢漂移。
KB_DIR = REPO_ROOT / "docs" / "knowledge_base" / "sample"

QUESTIONS_PATH = FIXTURES_DIR / "questions.yaml"


def load_kb() -> dict[str, str]:
    """读出测试知识库 {文档名: 全文}。用于校验引用文本是否真实存在于原文。"""
    kb: dict[str, str] = {}
    if not KB_DIR.exists():
        return kb
    for path in sorted(KB_DIR.iterdir()):
        if path.is_file() and path.suffix.lower() in {".md", ".txt"}:
            # utf-8-sig：吃掉 Windows 编辑器写入的 BOM，否则片段的偏移量会错位、
            # 引用文本的子串校验也会失败
            kb[path.name] = path.read_text(encoding="utf-8-sig")
    return kb


def kb_lines() -> dict[str, list[str]]:
    """{文档名: 按行切分的列表}，1 起算行号时用 lines[n-1]。"""
    return {name: text.splitlines() for name, text in load_kb().items()}


# =============================================================================
# 三、YAML 加载（优先 PyYAML，没有就用内置的最小解析器）
# =============================================================================


def _parse_scalar(raw: str) -> Any:
    """解析一个标量或行内列表。"""
    s = raw.strip()

    # 行内列表 [a, b, c]
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(part) for part in inner.split(",")]

    # 引号包裹的字符串
    if len(s) >= 2 and s[0] == s[-1] and s[0] in {'"', "'"}:
        return s[1:-1]

    low = s.lower()
    if low in {"true", "yes"}:
        return True
    if low in {"false", "no"}:
        return False
    if low in {"null", "~", ""}:
        return None if low != "" else ""
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return s


def _tokenize_yaml_subset(text: str) -> list[tuple[int, str]]:
    """把文本变成 (缩进, 内容) 序列，去掉空行、注释、文档分隔符。"""
    out: list[tuple[int, str]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        stripped = line.lstrip(" ")
        if stripped.startswith("#") or stripped == "---" or stripped == "...":
            continue
        indent = len(line) - len(stripped)
        out.append((indent, stripped.rstrip()))
    return out


def _parse_list(lines: list[tuple[int, str]], i: int, indent: int) -> tuple[list, int]:
    out: list = []
    while i < len(lines):
        ind, content = lines[i]
        if ind != indent or not content.startswith("- "):
            break
        rest = content[2:].strip()
        if not rest:
            # "-" 单独一行，后面缩进的内容才是值
            i += 1
            if i < len(lines) and lines[i][0] > indent:
                value, i = _parse_block(lines, i, lines[i][0])
                out.append(value)
            else:
                out.append(None)
            continue

        key, sep, value = rest.partition(":")
        if not sep:
            out.append(_parse_scalar(rest))
            i += 1
            continue

        item: dict[str, Any] = {}
        key = key.strip()
        if value.strip():
            item[key] = _parse_scalar(value)
            i += 1
        else:
            i += 1
            if i < len(lines) and lines[i][0] > indent + 2:
                item[key], i = _parse_block(lines, i, lines[i][0])
            else:
                item[key] = None

        # 同一层级的后续键
        while i < len(lines) and lines[i][0] == indent + 2 and not lines[i][1].startswith("- "):
            content2 = lines[i][1]
            k2, sep2, v2 = content2.partition(":")
            k2 = k2.strip()
            if not sep2:
                i += 1
                continue
            if v2.strip():
                item[k2] = _parse_scalar(v2)
                i += 1
            else:
                i += 1
                if i < len(lines) and lines[i][0] > indent + 2:
                    item[k2], i = _parse_block(lines, i, lines[i][0])
                else:
                    item[k2] = None
        out.append(item)
    return out, i


def _parse_map(lines: list[tuple[int, str]], i: int, indent: int) -> tuple[dict, int]:
    out: dict[str, Any] = {}
    while i < len(lines):
        ind, content = lines[i]
        if ind != indent or content.startswith("- "):
            break
        key, sep, value = content.partition(":")
        if not sep:
            i += 1
            continue
        key = key.strip()
        if value.strip():
            out[key] = _parse_scalar(value)
            i += 1
        else:
            i += 1
            if i < len(lines) and lines[i][0] > indent:
                out[key], i = _parse_block(lines, i, lines[i][0])
            else:
                out[key] = None
    return out, i


def _parse_block(lines: list[tuple[int, str]], i: int, indent: int) -> tuple[Any, int]:
    if i >= len(lines):
        return None, i
    if lines[i][1].startswith("- "):
        return _parse_list(lines, i, indent)
    return _parse_map(lines, i, indent)


def _mini_yaml_load(text: str) -> Any:
    """只支持本测试集用到的 YAML 子集：嵌套映射 / 映射列表 / 行内列表 / 标量。"""
    tokens = _tokenize_yaml_subset(text)
    if not tokens:
        return None
    value, _ = _parse_block(tokens, 0, tokens[0][0])
    return value


_QUESTION_DEFAULTS = {
    "suite": "quality",
    "priority": "P1",
    "category": "general",
    "automated": True,
    "requires": "any",
    "note": "",
}


def load_questions(path: Path | None = None) -> list[dict[str, Any]]:
    """加载并规范化用例集。"""
    path = Path(path) if path else QUESTIONS_PATH
    text = path.read_text(encoding="utf-8")

    parsed = None
    try:  # 装了 PyYAML 就用它（支持更多语法）
        import yaml  # type: ignore

        parsed = yaml.safe_load(text)
    except Exception:
        parsed = _mini_yaml_load(text)

    if not isinstance(parsed, list):
        raise ValueError(f"{path} 解析失败：顶层应当是列表，实际是 {type(parsed).__name__}")

    cases: list[dict[str, Any]] = []
    for raw in parsed:
        if not isinstance(raw, dict) or "id" not in raw:
            continue
        case = dict(_QUESTION_DEFAULTS)
        case.update(raw)
        case.setdefault("expect", {})
        if not isinstance(case["expect"], dict):
            case["expect"] = {}
        case["expect"].setdefault("expect_http_status", 200)
        case["expect"].setdefault("expect_done", True)
        cases.append(case)
    return cases


def get_case(case_id: str) -> dict[str, Any]:
    for case in load_questions():
        if case["id"] == case_id:
            return case
    raise KeyError(f"用例不存在: {case_id}")


def expand_question(question: str) -> str:
    """把用例里的占位符替换成真实请求内容。"""
    if question == "__LONG_QUESTION__":
        return "年假" * (QUESTION_MAX_LEN + 1000)  # 3000 字符，超过上限
    return question


# =============================================================================
# 四、SSE 客户端
# =============================================================================


@dataclass
class Event:
    """一条 SSE 事件。"""

    name: str
    data: dict[str, Any]
    t_ms: float  # 相对请求发出时刻的毫秒数


@dataclass
class ChatStream:
    """一次 /api/chat 调用的完整结果。"""

    status_code: int = 0
    content_type: str = ""
    events: list[Event] = field(default_factory=list)
    raw_body: str = ""
    json_body: Any = None
    transport_error: str | None = None
    aborted: bool = False
    total_ms: float = 0.0

    # ---- 便捷属性 ----

    @property
    def event_names(self) -> list[str]:
        return [e.name for e in self.events]

    @property
    def answer(self) -> str:
        return "".join(
            e.data.get("delta", "")
            for e in self.events
            if e.name == EV_TOKEN and isinstance(e.data.get("delta"), str)
        )

    @property
    def token_events(self) -> list[Event]:
        return [e for e in self.events if e.name == EV_TOKEN]

    @property
    def ttft_ms(self) -> float | None:
        toks = self.token_events
        return toks[0].t_ms if toks else None

    @property
    def token_span_ms(self) -> float:
        toks = self.token_events
        return (toks[-1].t_ms - toks[0].t_ms) if len(toks) >= 2 else 0.0

    @property
    def is_stream(self) -> bool:
        return SSE_CONTENT_TYPE in (self.content_type or "")

    @property
    def citations(self) -> list[dict[str, Any]]:
        refs: list[dict[str, Any]] = []
        for e in self.events:
            if e.name == EV_CITATION:
                got = e.data.get("refs")
                if isinstance(got, list):
                    refs.extend(r for r in got if isinstance(r, dict))
        return refs

    @property
    def citation_docs(self) -> list[str]:
        docs: list[str] = []
        for ref in self.citations:
            doc = ref.get("doc_name")
            if isinstance(doc, str) and doc and doc not in docs:
                docs.append(doc)
        return docs

    @property
    def tool_calls(self) -> list[dict[str, Any]]:
        return [e.data for e in self.events if e.name == EV_TOOL_CALL]

    @property
    def tool_results(self) -> list[dict[str, Any]]:
        return [e.data for e in self.events if e.name == EV_TOOL_RESULT]

    @property
    def hit_docs(self) -> list[str]:
        """从 tool_result 里抽出真正被检索到的文档名（用于检查不该出现的文档有没有混进来）。"""
        docs: list[str] = []
        for result in self.tool_results:
            payload = result.get("data") or {}
            for hit in payload.get("hits") or []:
                if isinstance(hit, dict):
                    doc = hit.get("doc_name")
                    if isinstance(doc, str) and doc and doc not in docs:
                        docs.append(doc)
        return docs

    @property
    def hit_chunks(self) -> dict[str, dict[str, Any]]:
        """{chunk_id: hit}，引用真实性校验用。"""
        out: dict[str, dict[str, Any]] = {}
        for result in self.tool_results:
            payload = result.get("data") or {}
            for hit in payload.get("hits") or []:
                if isinstance(hit, dict) and hit.get("chunk_id"):
                    out[hit["chunk_id"]] = hit
        return out

    @property
    def errors(self) -> list[dict[str, Any]]:
        return [e.data for e in self.events if e.name == EV_ERROR]

    @property
    def error_codes(self) -> list[str]:
        return [str(e.get("code")) for e in self.errors]

    @property
    def has_done(self) -> bool:
        return EV_DONE in self.event_names

    @property
    def done_event(self) -> dict[str, Any] | None:
        for e in self.events:
            if e.name == EV_DONE:
                return e.data
        return None

    @property
    def finish_reason(self) -> str | None:
        done = self.done_event
        return done.get("finish_reason") if done else None

    def ref_markers(self) -> list[int]:
        """从答案正文里抽出 [1] [2] 这类引用标记。"""
        return [int(m) for m in _REF_MARK_RE.findall(self.answer)]

    def debug(self, limit: int = 40) -> str:
        """失败时打印用的可读摘要。"""
        lines = [
            f"HTTP {self.status_code}  content-type={self.content_type!r}  "
            f"total={self.total_ms:.1f}ms  aborted={self.aborted}",
        ]
        if self.transport_error:
            lines.append(f"transport_error: {self.transport_error}")
        if self.json_body is not None:
            lines.append("json_body: " + json.dumps(self.json_body, ensure_ascii=False)[:800])
        for ev in self.events[:limit]:
            payload = json.dumps(ev.data, ensure_ascii=False)
            if len(payload) > 240:
                payload = payload[:240] + "…"
            lines.append(f"  [{ev.t_ms:7.1f}ms] {ev.name:<12} {payload}")
        if len(self.events) > limit:
            lines.append(f"  … 共 {len(self.events)} 个事件")
        return "\n".join(lines)


def _decode_data(raw: str) -> dict[str, Any]:
    """解析一帧的 data 内容。非 JSON 时返回 {'_raw': 原文}。"""
    raw = raw.strip()
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return {"_raw": raw}
    return value if isinstance(value, dict) else {"_value": value}


def post_chat(
    base_url: str,
    question: str,
    *,
    session_id: str | None = None,
    top_k: int | None = None,
    timeout: float = 120.0,
    abort_after_tokens: int | None = None,
    endpoint: str = "/api/chat",
) -> ChatStream:
    """调用一次问答接口，把整条 SSE 流读完并结构化。

    参数
    ----
    base_url : 例如 http://127.0.0.1:8000
    question : 用户问题
    abort_after_tokens : 收到 N 个 token 后主动断开连接（模拟客户端中途取消）
    """
    parsed = urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or ""
    path = path if path.endswith(endpoint) else path.rstrip("/") + endpoint

    conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(host, port, timeout=timeout)

    body: dict[str, Any] = {"question": question}
    if session_id is not None:
        body["session_id"] = session_id
    if top_k is not None:
        body["top_k"] = top_k
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": SSE_CONTENT_TYPE,
        "Content-Length": str(len(payload)),
    }

    stream = ChatStream()
    t0 = time.perf_counter()

    def elapsed_ms() -> float:
        return (time.perf_counter() - t0) * 1000.0

    try:
        conn.request("POST", path, body=payload, headers=headers)
        resp = conn.getresponse()
    except Exception as exc:  # noqa: BLE001 - 连接失败要变成可断言的字段，而不是抛异常
        stream.transport_error = f"{type(exc).__name__}: {exc}"
        stream.total_ms = elapsed_ms()
        conn.close()
        return stream

    stream.status_code = resp.status
    stream.content_type = resp.getheader("Content-Type", "") or ""

    # ---- 非流式响应（参数错误等）----
    if resp.status != 200 or SSE_CONTENT_TYPE not in stream.content_type:
        raw = resp.read()
        stream.total_ms = elapsed_ms()
        stream.raw_body = raw.decode("utf-8", "replace")
        try:
            stream.json_body = json.loads(stream.raw_body)
        except json.JSONDecodeError:
            stream.json_body = None
        conn.close()
        return stream

    # ---- 流式响应 ----
    name: str | None = None
    data_lines: list[str] = []
    token_seen = 0

    try:
        while True:
            line = resp.readline()
            if not line:
                break
            text = line.decode("utf-8", "replace").rstrip("\r\n")

            if not text:  # 空行 = 一帧结束
                if name is not None or data_lines:
                    event = Event(name or "message", _decode_data("\n".join(data_lines)), elapsed_ms())
                    stream.events.append(event)
                    name, data_lines = None, []
                    if event.name == EV_TOKEN:
                        token_seen += 1
                        if abort_after_tokens and token_seen >= abort_after_tokens:
                            stream.aborted = True
                            break
                    if event.name == EV_DONE:
                        break
                continue

            if text.startswith(":"):  # SSE 注释/心跳
                continue

            field_name, _, value = text.partition(":")
            if value.startswith(" "):
                value = value[1:]
            field_name = field_name.strip()
            if field_name == "event":
                name = value.strip()
            elif field_name == "data":
                data_lines.append(value)
            # id / retry 忽略
    except Exception as exc:  # noqa: BLE001 - 断流
        stream.transport_error = f"{type(exc).__name__}: {exc}"
    finally:
        stream.total_ms = elapsed_ms()
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    return stream


# =============================================================================
# 五、契约校验
# =============================================================================


def validate_event_sequence(stream: ChatStream, require_done: bool = True) -> list[str]:
    """按接口规范第 5 节逐条检查事件顺序，返回违规列表（空 = 合规）。

    require_done 设为 False 时，不要求流以 done 结束。
    这两个场景本来就允许没有 done：
      * 中途发生了 fatal 错误（错误码已经说明了结局）
      * 流被异常截断（正是"流中断"用例要检测的现象）
    """
    violations: list[str] = []
    names = stream.event_names

    if not names:
        return ["没有任何 SSE 事件"]

    if names[0] != EV_START:
        violations.append(f"第一个事件必须是 start，实际是 {names[0]!r}")

    if EV_START in names[1:]:
        violations.append("start 事件重复出现")

    if names.count(EV_DONE) > 1:
        violations.append("done 事件重复出现")

    if EV_DONE in names and names[-1] != EV_DONE:
        after = [n for n in names[names.index(EV_DONE) + 1 :]]
        violations.append(f"done 之后不允许再有事件，实际还有 {after}")

    has_fatal = any(e.name == EV_ERROR and e.data.get("fatal") is True for e in stream.events)
    if stream.aborted or stream.transport_error or has_fatal or not require_done:
        pass  # 这几种情况下没有 done 是允许的
    elif EV_DONE not in names:
        violations.append("流正常结束但没有 done 事件")

    if not stream.token_events and not stream.errors:
        violations.append("既没有 token 也没有 error，前端会一直转圈")

    # token 的 payload 必须是 delta
    for idx, ev in enumerate(stream.events):
        if ev.name == EV_TOKEN and not isinstance(ev.data.get("delta"), str):
            violations.append(f"第 {idx} 个 token 事件缺少字符串字段 delta，payload={ev.data}")
            break

    # citation 必须在 done 之前
    if EV_CITATION in names and EV_DONE in names:
        if names.index(EV_CITATION) > names.index(EV_DONE):
            violations.append("citation 出现在 done 之后")

    # citation 结构
    for ev in stream.events:
        if ev.name != EV_CITATION:
            continue
        refs = ev.data.get("refs")
        if not isinstance(refs, list) or not refs:
            violations.append(f"citation 的 refs 必须是非空数组，实际={refs!r}")
            continue
        for ref in refs:
            if not isinstance(ref, dict):
                violations.append("refs 的元素必须是对象")
                continue
            for required in ("ref_id", "chunk_id", "doc_name"):
                if not ref.get(required):
                    violations.append(f"引用缺少必填字段 {required}: {ref}")

    # tool_call 必须配对 tool_result
    call_ids = {c.get("call_id") for c in stream.tool_calls if c.get("call_id")}
    result_ids = {r.get("call_id") for r in stream.tool_results if r.get("call_id")}
    missing = call_ids - result_ids
    if missing:
        violations.append(f"这些 tool_call 没有配对的 tool_result: {sorted(missing)}")

    # fatal error 之后不得再有 token
    fatal_at = None
    for idx, ev in enumerate(stream.events):
        if ev.name == EV_ERROR and ev.data.get("fatal") is True:
            fatal_at = idx
            break
    if fatal_at is not None:
        later = [e.name for e in stream.events[fatal_at + 1 :]]
        if EV_TOKEN in later:
            violations.append("fatal 错误之后仍然出现了 token 事件")

    # 未知错误码
    for code in stream.error_codes:
        if code not in ALL_ERROR_CODES:
            violations.append(f"未在契约中定义的错误码: {code!r}")

    # 事件名必须在契约内
    for n in names:
        if n not in EVENT_TYPES:
            violations.append(f"未在契约中定义的事件类型: {n!r}")
            break

    return violations


def find_secret_leaks(text: str) -> list[str]:
    """检查文本里有没有不该暴露的东西（key、堆栈、绝对路径、内网地址）。"""
    return [p.pattern for p in _SECRET_PATTERNS if p.search(text or "")]


def validate_citation_integrity(
    stream: ChatStream,
    kb: dict[str, str] | None = None,
) -> list[str]:
    """引用三对照的第 1、2 层校验（第 3 层的正文标记在测试里单独查）。

    1. ref_id 必须连续、从 1 开始
    2. chunk_id 必须真实存在于本轮 tool_result 里（若后端没发 tool_result 则跳过该层）
    3. 引用文本必须是 source_path 所指文档的真实子串
    """
    violations: list[str] = []
    refs = stream.citations
    if not refs:
        return ["没有任何引用"]

    # 第 1 层：ref_id
    ref_ids = [r.get("ref_id") for r in refs]
    if ref_ids != list(range(1, len(ref_ids) + 1)):
        violations.append(f"ref_id 应当是 1..N 连续递增，实际={ref_ids}")

    # 第 2 层：chunk_id 是否来自检索结果
    result_chunks: set[str] = set()
    for tr in stream.tool_results:
        data = tr.get("data") or {}
        for hit in data.get("hits") or []:
            if isinstance(hit, dict) and hit.get("chunk_id"):
                result_chunks.add(hit["chunk_id"])
    if result_chunks:
        for ref in refs:
            cid = ref.get("chunk_id")
            if cid and cid not in result_chunks:
                violations.append(f"引用 {cid!r} 不在本轮检索结果中（疑似凭空编造）：{sorted(result_chunks)}")

    # 第 3 层：引用文本真实性
    kb = kb if kb is not None else load_kb()
    for ref in refs:
        doc = ref.get("doc_name")
        quote = ref.get("text")
        if not quote:
            continue
        if doc not in kb:
            violations.append(f"引用了知识库中不存在的文档: {doc!r}")
            continue
        if quote.strip() not in kb[doc]:
            violations.append(
                f"引用文本不是 {doc} 的真实内容（可能被模型改写或编造）："
                f"{quote.strip()[:60]!r}"
            )
    return violations
