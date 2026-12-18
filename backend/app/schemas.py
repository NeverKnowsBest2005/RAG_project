"""契约层：全项目共用的数据模型（v2.0）。

- 对外：ChatRequest / ChatResponse / CitationRef
- 对内：StreamChunk（模型层输出的增量）、QaEvent（编排层交给 HTTP 层的事件）

v2.0 在 v1.1 基础上做“只增不改”的扩展：
- ChatRequest 新增可选 user_id；session_id 为空时由后端创建游客会话；
- CitationRef 新增 doc_id/end_line/page_no/locator，start_line 允许为空（PDF 用 page_no）；
- QaEvent 新增 memory 事件，start 事件带 contract_version="2.0"。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: 当前契约版本；/health、start 事件都要带上，便于联调时发现版本不一致
CONTRACT_VERSION = "3.0"


class Message(BaseModel):
    """一轮对话消息。"""

    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str = Field(..., max_length=8000)


class CitationRef(BaseModel):
    """一条引用来源（v2.0）。

    字段与 docs/接口规范-v2.md §4.3 citation.refs[] 一一对应。
    source_path 保留；文本类文档给 start_line/end_line，PDF 给 page_no，
    旧前端遇到 start_line=null 时应显示占位而不是崩溃。
    """

    model_config = ConfigDict(extra="ignore")

    ref_id: int = Field(..., ge=1, description="从 1 开始连续编号，与正文 [n] 对应")
    chunk_id: str = Field(..., min_length=1, description="必须与检索模块返回的 chunk_id 完全一致")
    doc_id: str | None = Field(default=None, description="内部文档 ID；旧引用可为空")
    doc_name: str = Field(..., min_length=1)
    chunk_index: int = Field(..., ge=0)
    score: float = Field(..., ge=0.0, le=1.0)
    source_path: str = Field(..., min_length=1, description="仓库相对路径，正斜杠")
    start_line: int | None = Field(default=None, ge=1, description="文本片段起始行；PDF 可为空")
    end_line: int | None = Field(default=None, ge=1, description="文本片段结束行；可选")
    page_no: int | None = Field(default=None, ge=1, description="PDF 页码；可选")
    locator: dict[str, Any] | None = Field(default=None, description="line/page 定位对象；可选")
    text: str = ""


class ChatRequest(BaseModel):
    """前端提问请求体（v1.1 = 接口规范 v1.0 §3 + 两处向后兼容扩展）。"""

    model_config = ConfigDict(extra="ignore")

    question: str = Field(..., min_length=1, max_length=2000)
    session_id: str | None = Field(default=None, max_length=64)
    user_id: str | None = Field(default=None, max_length=64)
    top_k: int = Field(default=5, ge=1, le=20)
    history: list[Message] = Field(default_factory=list, max_length=100)
    stream: bool = True
    npc_id: str | None = Field(default=None, max_length=64)
    skill_auto: bool = True
    #: 弃用：v1.0 之前的会话字段名，保留只为不打断已经按旧文档开工的前端
    conversation_id: str | None = Field(default=None, max_length=64, deprecated=True)

    @field_validator("question")
    @classmethod
    def _strip_question(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("question 不能是空白字符")
        return value

    @property
    def effective_session_id(self) -> str | None:
        """session_id 优先，conversation_id 作为弃用别名兜底。"""
        return self.session_id or self.conversation_id


class ChatResponse(BaseModel):
    """stream=false 时的响应体（v1.1 起仅作为可选调试接口，不进验收用例）。"""

    answer: str
    refs: list[CitationRef] = Field(default_factory=list)
    message_id: str = ""
    session_id: str = ""
    user_id: str = ""


class StreamChunk(BaseModel):
    """模型层产生的统一增量，HTTP 层与 Agent 层都只认这一种结构。"""

    model_config = ConfigDict(extra="ignore")

    kind: Literal["content", "tool_call", "finish"]
    delta: str = ""
    tool_call: dict[str, Any] | None = None
    finish_reason: str | None = None


class QaEvent(BaseModel):
    """编排层交给 HTTP 层的统一事件。

    v1.1：kind="sources" → kind="citation"，载荷字段 sources → refs。
    v1.2：新增 tool_call / tool_result / error —— Agent 接入后，前端要能看到
          「正在检索知识库…」的状态，也必须能收到非致命错误（工具失败不中断回答）。
    """

    model_config = ConfigDict(extra="ignore")

    kind: Literal[
        "chunk", "citation", "tool_call", "tool_result", "error", "done", "memory",
        "skill", "npc",
    ]
    chunk: StreamChunk | None = None
    refs: list[CitationRef] = Field(default_factory=list)
    #: tool_call / tool_result / error / memory 的载荷，原样透传给前端
    tool: dict[str, Any] | None = None
    memory: dict[str, Any] | None = None
    skill: dict[str, Any] | None = None
    npc: dict[str, Any] | None = None
    done: dict[str, Any] | None = None
