"""Agent 记忆模块：上下文、压缩、偏好与服务封装。"""

from memory.compressor import CompressionResult, TokenBudgetCompressor
from memory.context import (
    ContextBuildResult,
    ContextBuilder,
    MemoryContext,
    estimate_tokens,
    resolve_followup,
)
from memory.preferences import (
    Preference,
    PreferenceError,
    PreferenceService,
    build_preference_block,
)
from memory.service import CompressionScheduler, MemoryService

__all__ = [
    "CompressionResult",
    "CompressionScheduler",
    "ContextBuildResult",
    "ContextBuilder",
    "MemoryContext",
    "MemoryService",
    "Preference",
    "PreferenceError",
    "PreferenceService",
    "TokenBudgetCompressor",
    "build_preference_block",
    "estimate_tokens",
    "resolve_followup",
]
