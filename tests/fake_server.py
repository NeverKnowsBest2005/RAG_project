"""契约参考实现：一个严格遵守 docs/接口规范.md 的假后端。

它有三个用处：

1. **让测试套件今天就能跑。** 真后端还没写，测试不能干等着。
   成员六用它验证"测试本身是对的"，避免上线后才发现测试自己写错了。
2. **给成员一（前端）当联调目标。** 后端还没出来时，前端可以对着它把流式渲染、
   引用展示、错误态全部开发完。启动方式见文件末尾。
3. **给成员二（后端）当对照。** 拿不准某个场景该发什么事件时，看这里。

注意：**它不是产品代码。** 检索算法是极简版，不要复制到 retrieval/ 里去。
它只负责把这几个测试场景稳定地演出来。

异常触发标记（问句中包含即触发，仅用于测试）
----------------------------------------------
    __TRIGGER_TIMEOUT__     模型超时
    __TRIGGER_LLM500__      模型上游 500
    __TRIGGER_ABORT__       推出 3 个 token 后断流
    __TRIGGER_TOOLARGS__    工具参数校验失败
    __TRIGGER_UNKNOWNTOOL__ 模型请求了未注册的工具
    __TRIGGER_LOOP__        模型无限要求检索
    __TRIGGER_EMPTYKB__     检索结果为空

独立启动：
    python -m tests.fake_server --port 8000
"""

from __future__ import annotations

import argparse
import json
import math
import re
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from tests.protocol import (
    CONTRACT_VERSION,
    EMPTY_KB_MARKER,
    EV_CITATION,
    EV_DONE,
    EV_ERROR,
    EV_START,
    EV_TOKEN,
    EV_TOOL_CALL,
    EV_TOOL_RESULT,
    MAX_TOOL_ITERATIONS,
    QUESTION_MAX_LEN,
    SSE_CONTENT_TYPE,
    TOP_K_DEFAULT,
    TOP_K_MAX,
    load_kb,
)

#: 单个片段的最大字符数。故意设小，让长段落跨越 chunk 边界，
#: 这样 E2E-08（切分边界）才有实际意义。
MAX_CHUNK_CHARS = 220

#: 低于这个分数就认为"知识库里没有相关内容"，走兜底话术
MIN_SCORE = 0.16

#: 一次回答最多引用几个片段
MAX_REFS = 3

#: 已废止文档的分数惩罚系数（真实系统应当直接过滤掉，这里用降权演示）
DEPRECATED_PENALTY = 0.25

#: 每个 token 事件之间的间隔，用来制造可观测的流式时间差
TOKEN_DELAY_MS = 6


# =============================================================================
# 一、中文分词与索引
# =============================================================================

_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_ALNUM = re.compile(r"[a-z0-9]+")
_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def tokenize(text: str) -> list[str]:
    """中文字符二元组 + 英文/数字词。够用就好，不做停用词表。"""
    lowered = text.lower()
    tokens = _ALNUM.findall(lowered)
    for run in _CJK_RUN.findall(lowered):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


def doc_status(text: str) -> str:
    """从 YAML front matter 里读文档状态，默认 active。"""
    match = _FRONT_MATTER.match(text)
    if not match:
        return "active"
    found = re.search(r"^status:\s*(\S+)", match.group(1), re.MULTILINE)
    return found.group(1).strip().lower() if found else "active"


def _blocks(text: str) -> list[tuple[int, int]]:
    """按空行切块，返回字符区间。区间本身是原文的一部分，保证引用可回溯。"""
    spans: list[tuple[int, int]] = []
    start = 0
    for match in re.finditer(r"\n[ \t]*\n", text):
        if match.start() > start:
            spans.append((start, match.start()))
        start = match.end()
    if start < len(text):
        spans.append((start, len(text)))
    return spans


def _split_block(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """超长块按句子切开，保证句子不被腰斩（否则引用会断在半句话上）。"""
    if end - start <= MAX_CHUNK_CHARS:
        return [(start, end)]

    segment = text[start:end]
    cuts = [0]
    for match in re.finditer(r"(?<=[。；！？])", segment):
        if match.end() < len(segment):
            cuts.append(match.end())
    cuts.append(len(segment))

    pieces: list[tuple[int, int]] = []
    piece_start = 0
    for cut in cuts[1:]:
        if cut - piece_start > MAX_CHUNK_CHARS and piece_start < cut:
            pieces.append((start + piece_start, start + cut))
            piece_start = cut
    if piece_start < len(segment):
        pieces.append((start + piece_start, start + len(segment)))
    return pieces or [(start, end)]


def _split_document(doc_name: str, text: str) -> list[dict[str, Any]]:
    """把一篇文档切成带行号的片段。片段文本是原文的逐字切片。"""
    blocks = _blocks(text)
    # 跳过 front matter，它只是元数据，不该进检索
    if blocks and text[blocks[0][0] : blocks[0][1]].lstrip().startswith("---"):
        blocks = blocks[1:]

    pieces: list[tuple[int, int]] = []
    for block_start, block_end in blocks:
        pieces.extend(_split_block(text, block_start, block_end))

    ranges: list[tuple[int, int]] = []
    current: list[int] | None = None
    for piece_start, piece_end in pieces:
        if current is None:
            current = [piece_start, piece_end]
        elif piece_end - current[0] <= MAX_CHUNK_CHARS:
            current[1] = piece_end
        else:
            ranges.append((current[0], current[1]))
            current = [piece_start, piece_end]
    if current is not None:
        ranges.append((current[0], current[1]))

    status = doc_status(text)
    chunks: list[dict[str, Any]] = []
    for index, (range_start, range_end) in enumerate(ranges):
        body = text[range_start:range_end].strip()
        if not body:
            continue
        chunks.append(
            {
                "doc_name": doc_name,
                "chunk_index": index,
                "chunk_id": f"{doc_name}::c{index:04d}",
                "text": body,
                "source_path": f"knowledge_base/sample/{doc_name}",
                "start_line": text.count("\n", 0, range_start) + 1,
                "status": status,
            }
        )
    return chunks


class ChunkIndex:
    """极简 BM25 风味索引：用 IDF 加权的覆盖率当相关性分数（0..1）。"""

    def __init__(self) -> None:
        self.chunks: list[dict[str, Any]] = []
        self._idf: dict[str, float] = {}

    def build(self) -> None:
        kb = load_kb()
        self.chunks = []
        for doc_name in sorted(kb):
            self.chunks.extend(_split_document(doc_name, kb[doc_name]))

        df: Counter[str] = Counter()
        for chunk in self.chunks:
            chunk["_tokens"] = Counter(tokenize(chunk["text"]))
            for token in chunk["_tokens"]:
                df[token] += 1

        total = max(1, len(self.chunks))
        self._idf = {tok: math.log(1.0 + total / (1.0 + count)) for tok, count in df.items()}

    def _idf_of(self, token: str) -> float:
        # 词表里没有的词给较高 idf：让"问了知识库没有的东西"明显拉低覆盖率
        return self._idf.get(token, math.log(1.0 + max(1, len(self.chunks))))

    def search(self, query: str, top_k: int = TOP_K_DEFAULT) -> list[dict[str, Any]]:
        query_tokens = list(dict.fromkeys(tokenize(query)))
        if not query_tokens:
            return []
        denominator = sum(self._idf_of(t) for t in query_tokens) or 1.0

        scored: list[tuple[float, dict[str, Any]]] = []
        for chunk in self.chunks:
            # 已废止的文档不得进入检索结果 —— 这是 docs/接口规范.md 第 9 节的硬性要求
            if chunk.get("status") == "deprecated":
                continue
            tf: Counter[str] = chunk["_tokens"]
            numerator = 0.0
            for token in query_tokens:
                freq = tf.get(token, 0)
                if freq:
                    numerator += self._idf_of(token) * (1.0 + 0.25 * math.log(freq))
            if numerator <= 0:
                continue
            scored.append((min(1.0, numerator / denominator), chunk))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [{**chunk, "score": round(score, 4)} for score, chunk in scored[:top_k]]


# =============================================================================
# 二、答案合成
# =============================================================================


def _pick_refs(
    hits: list[dict[str, Any]],
    min_relative: float = 0.4,
    per_doc_limit: int = 2,
) -> list[dict[str, Any]]:
    """挑出要引用的片段。

    * 每个文档最多取 per_doc_limit 段：既保证多跳问题能跨文档，
      又允许同一份长文档贡献多段证据
    * 只保留和最佳结果分数接近的，避免把擦边内容塞进答案
    """
    if not hits:
        return []
    best = hits[0]["score"]
    picked: list[dict[str, Any]] = []
    per_doc: dict[str, int] = {}
    for hit in hits:
        if hit["score"] < best * min_relative:
            break
        doc = hit["doc_name"]
        if per_doc.get(doc, 0) >= per_doc_limit:
            continue
        per_doc[doc] = per_doc.get(doc, 0) + 1
        picked.append(hit)
        if len(picked) >= MAX_REFS:
            break
    return picked


def _compose_answer(picked: list[dict[str, Any]]) -> str:
    """用检索到的片段原文作答 —— 保证答案里的每个事实都能在引用里找到。"""
    parts: list[str] = []
    for offset, hit in enumerate(picked, start=1):
        doc = str(hit["doc_name"]).removesuffix(".md")
        body = " ".join(hit["text"].split())
        parts.append(f"根据《{doc}》的规定：{body}[{offset}]。")
    return "".join(parts)


# =============================================================================
# 三、HTTP 服务
# =============================================================================


class FakeServerState:
    index = ChunkIndex()

    @classmethod
    def warm_up(cls) -> None:
        cls.index.build()


def _error_body(code: str, message: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": message}}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"  # 靠关闭连接结束响应体，SSE 客户端读到 EOF 即止
    server_version = "RAGFakeServer/" + CONTRACT_VERSION

    # ---- 基础设施 ----

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003 - 覆盖基类
        if getattr(self.server, "verbose", False):
            super().log_message(fmt, *args)

    def _send_cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_cors()
        self.end_headers()
        self.wfile.write(body)

    def _begin_sse(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", f"{SSE_CONTENT_TYPE}; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self._send_cors()
        self.end_headers()

    def _emit(self, event: str, data: dict[str, Any]) -> None:
        frame = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        self.wfile.write(frame.encode("utf-8"))
        self.wfile.flush()

    def _emit_tokens(self, text: str) -> None:
        for start in range(0, len(text), 3):
            self._emit(EV_TOKEN, {"delta": text[start : start + 3]})
            if TOKEN_DELAY_MS:
                time.sleep(TOKEN_DELAY_MS / 1000.0)

    # ---- 路由 ----

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._send_cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?")[0] == "/health":
            self._send_json(
                200,
                {
                    "status": "ok",
                    "contract_version": CONTRACT_VERSION,
                    "kb_loaded": bool(FakeServerState.index.chunks),
                    "llm_reachable": True,
                    "mode": "fake",
                },
            )
            return
        self._send_json(404, _error_body("INVALID_PARAMS", f"未知路径 {self.path}"))

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?")[0] != "/api/chat":
            self._send_json(404, _error_body("INVALID_PARAMS", f"未知路径 {self.path}"))
            return

        # ---- 1. 解析与校验（发生在开流之前 -> 用 HTTP 状态码）----
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            payload = json.loads(raw.decode("utf-8") or "{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send_json(400, _error_body("INVALID_PARAMS", "请求体不是合法的 JSON"))
            return

        if not isinstance(payload, dict):
            self._send_json(400, _error_body("INVALID_PARAMS", "请求体必须是 JSON 对象"))
            return

        question = payload.get("question")
        if not isinstance(question, str) or not question.strip():
            self._send_json(400, _error_body("EMPTY_QUESTION", "question 不能为空"))
            return

        if len(question) > QUESTION_MAX_LEN:
            self._send_json(
                400,
                _error_body(
                    "QUESTION_TOO_LONG",
                    f"question 长度超过上限 {QUESTION_MAX_LEN}（实际 {len(question)}）",
                ),
            )
            return

        top_k = payload.get("top_k", TOP_K_DEFAULT)
        if not isinstance(top_k, int) or isinstance(top_k, bool) or not (1 <= top_k <= TOP_K_MAX):
            self._send_json(400, _error_body("INVALID_PARAMS", f"top_k 必须是 1..{TOP_K_MAX} 的整数"))
            return

        session_id = payload.get("session_id") or f"s-{int(time.time() * 1000)}"

        # ---- 2. 开流（之后一律是 200 + 事件）----
        self._begin_sse()
        message_id = f"m-{int(time.time() * 1000) % 100000:05d}"
        self._emit(
            EV_START,
            {"message_id": message_id, "session_id": session_id, "contract_version": CONTRACT_VERSION},
        )

        try:
            self._handle_stream(question, top_k)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    # ---- 场景分派 ----

    def _handle_stream(self, question: str, top_k: int) -> None:
        if "__TRIGGER_TIMEOUT__" in question:
            time.sleep(0.15)
            self._emit(EV_ERROR, {"code": "LLM_TIMEOUT", "message": "模型响应超时（30s）", "fatal": True})
            return

        if "__TRIGGER_LLM500__" in question:
            time.sleep(0.05)
            self._emit(EV_ERROR, {"code": "LLM_UPSTREAM_ERROR", "message": "模型服务返回 500", "fatal": True})
            return

        if "__TRIGGER_ABORT__" in question:
            for part in ("根据", "《员工", "手册》"):
                self._emit(EV_TOKEN, {"delta": part})
                time.sleep(0.01)
            # 模拟服务端在流中崩溃：不发 done，直接断开
            self.close_connection = True
            return

        if "__TRIGGER_TOOLARGS__" in question:
            self._emit(EV_TOOL_CALL, {"tool": "kb_search", "args": {}, "call_id": "c-001"})
            self._emit(
                EV_TOOL_RESULT,
                {
                    "tool": "kb_search",
                    "call_id": "c-001",
                    "ok": False,
                    "latency_ms": 1,
                    "error": {"code": "TOOL_ARG_INVALID", "message": "缺少必填参数 query"},
                },
            )
            self._emit(
                EV_ERROR,
                {"code": "TOOL_ARG_INVALID", "message": "检索参数校验失败，已跳过检索", "fatal": False},
            )
            self._emit_tokens(f"{EMPTY_KB_MARKER}，本次检索未能执行，建议换个问法重试。")
            self._emit(EV_DONE, {"finish_reason": "stop"})
            return

        if "__TRIGGER_UNKNOWNTOOL__" in question:
            self._emit(EV_TOOL_CALL, {"tool": "web_search", "args": {"q": "x"}, "call_id": "c-001"})
            self._emit(
                EV_TOOL_RESULT,
                {
                    "tool": "web_search",
                    "call_id": "c-001",
                    "ok": False,
                    "latency_ms": 0,
                    "error": {"code": "UNKNOWN_TOOL", "message": "未注册的工具 web_search"},
                },
            )
            self._emit(
                EV_ERROR,
                {"code": "UNKNOWN_TOOL", "message": "模型请求了未注册的工具，已忽略", "fatal": False},
            )
            self._emit_tokens(f"{EMPTY_KB_MARKER}，我无法调用该工具，请换个方式提问。")
            self._emit(EV_DONE, {"finish_reason": "stop"})
            return

        if "__TRIGGER_LOOP__" in question:
            for i in range(MAX_TOOL_ITERATIONS):
                call_id = f"c-{i + 1:03d}"
                self._emit(EV_TOOL_CALL, {"tool": "kb_search", "args": {"query": "年假"}, "call_id": call_id})
                self._emit(
                    EV_TOOL_RESULT,
                    {
                        "tool": "kb_search",
                        "call_id": call_id,
                        "ok": True,
                        "hit_count": 1,
                        "latency_ms": 1,
                        "data": {"hits": []},
                    },
                )
            self._emit(
                EV_ERROR,
                {
                    "code": "MAX_TOOL_ITERATIONS",
                    "message": f"工具调用达到上限 {MAX_TOOL_ITERATIONS}，已强制收敛",
                    "fatal": False,
                },
            )
            self._emit_tokens(f"检索次数已达上限，{EMPTY_KB_MARKER}。")
            self._emit(EV_DONE, {"finish_reason": "max_iterations"})
            return

        if "__TRIGGER_EMPTYKB__" in question:
            self._emit(EV_TOOL_CALL, {"tool": "kb_search", "args": {"query": question}, "call_id": "c-001"})
            self._emit(
                EV_TOOL_RESULT,
                {"tool": "kb_search", "call_id": "c-001", "ok": True, "hit_count": 0, "latency_ms": 2},
            )
            self._emit_tokens(f"{EMPTY_KB_MARKER}，我无法回答这个问题。建议补充相关制度文档后重试。")
            self._emit(EV_DONE, {"finish_reason": "stop"})
            return

        # ---- 正常链路 ----
        index = FakeServerState.index
        self._emit(
            EV_TOOL_CALL,
            {"tool": "kb_search", "args": {"query": question, "top_k": top_k}, "call_id": "c-001"},
        )
        started = time.perf_counter()
        hits = index.search(question, top_k)
        self._emit(
            EV_TOOL_RESULT,
            {
                "tool": "kb_search",
                "call_id": "c-001",
                "ok": True,
                "hit_count": len(hits),
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "data": {
                    "hits": [
                        {
                            "chunk_id": h["chunk_id"],
                            "doc_name": h["doc_name"],
                            "chunk_index": h["chunk_index"],
                            "score": h["score"],
                            "text": h["text"],
                            "source_path": h["source_path"],
                            "start_line": h["start_line"],
                        }
                        for h in hits
                    ]
                },
            },
        )

        best = hits[0]["score"] if hits else 0.0
        if not hits or best < MIN_SCORE:
            self._emit_tokens(f"{EMPTY_KB_MARKER}，我无法回答这个问题。建议补充相关制度文档后重试。")
            self._emit(EV_DONE, {"finish_reason": "stop"})
            return

        picked = _pick_refs(hits)
        if not picked:
            self._emit_tokens(f"{EMPTY_KB_MARKER}，我无法从检索到的内容中确认答案。")
            self._emit(EV_DONE, {"finish_reason": "stop"})
            return

        refs = [
            {
                "ref_id": offset,
                "chunk_id": hit["chunk_id"],
                "doc_name": hit["doc_name"],
                "chunk_index": hit["chunk_index"],
                "score": hit["score"],
                "source_path": hit["source_path"],
                "start_line": hit["start_line"],
                "text": hit["text"],
            }
            for offset, hit in enumerate(picked, start=1)
        ]
        self._emit(EV_CITATION, {"refs": refs})
        self._emit_tokens(_compose_answer(picked))
        self._emit(EV_DONE, {"finish_reason": "stop", "usage": {"prompt_tokens": 0, "completion_tokens": 0}})


def create_server(host: str = "127.0.0.1", port: int = 0, verbose: bool = False) -> ThreadingHTTPServer:
    FakeServerState.warm_up()
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.verbose = verbose  # type: ignore[attr-defined]
    return server


def start_background(host: str = "127.0.0.1", port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    """在后台线程里起服务，返回 (server, base_url)。测试用。"""
    server = create_server(host, port)
    thread = threading.Thread(target=server.serve_forever, name="fake-server", daemon=True)
    thread.start()
    bound_host, bound_port = server.server_address[:2]
    return server, f"http://{bound_host}:{bound_port}"


def main() -> None:
    parser = argparse.ArgumentParser(description="启动契约参考实现的假后端")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    server = create_server(args.host, args.port, args.verbose)
    host, port = server.server_address[:2]
    chunks = len(FakeServerState.index.chunks)
    print(f"假后端已启动： http://{host}:{port}")
    print("  POST /api/chat   流式问答（契约 v" + CONTRACT_VERSION + "）")
    print("  GET  /health     健康检查")
    print(f"  已加载测试知识库：{chunks} 个片段")
    print("按 Ctrl+C 停止")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
