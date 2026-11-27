"""记忆服务：为 backend 提供上下文准备、偏好推断和回合后压缩。"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

from memory.compressor import CompressionResult, Summarizer, TokenBudgetCompressor
from memory.context import ContextBuilder, ContextBuildResult, MemoryContext
from memory.preferences import PreferenceService


class MemoryService:
    """同步实现；backend 可在上一轮 done 之后放到线程池执行 after_turn。"""

    def __init__(
        self,
        *,
        preference_service: PreferenceService | None = None,
        compressor: TokenBudgetCompressor | None = None,
        builder: ContextBuilder | None = None,
    ) -> None:
        self.preference_service = preference_service or PreferenceService()
        self.compressor = compressor or TokenBudgetCompressor()
        self.builder = builder or ContextBuilder()

    def prepare(
        self,
        memory_context: dict | MemoryContext,
        question: str,
        system_prompt: str,
    ) -> tuple[MemoryContext, ContextBuildResult]:
        context = MemoryContext.from_payload(memory_context)
        built = self.builder.build(context, question, system_prompt)
        return context, built

    def after_turn(
        self,
        memory_context: dict | MemoryContext,
        *,
        question: str,
        answer: str,
        assistant_message_id: str = "",
        summarizer: Summarizer | None = None,
    ) -> dict[str, Any]:
        context = MemoryContext.from_payload(memory_context)
        context.history.append(
            {
                "role": "assistant",
                "content": str(answer or "").strip(),
                "message_id": assistant_message_id,
            }
        )

        updates: dict[str, Any] = {
            "preferences": [],
            "inferred_preferences": [],
            "compressed": False,
            "summary": context.summary,
            "summary_tokens": context.summary_tokens,
            "summary_covered_message_id": context.summary_covered_message_id,
            "compression_failed": False,
            "kept_turns": context.kept_turns,
        }

        if context.inference_enabled:
            inferred = self.preference_service.infer_from_text(
                context.user_id, question
            )
            updates["inferred_preferences"] = [item.to_dict() for item in inferred]
            updates["preferences"] = [
                item.to_dict()
                for item in self.preference_service.applied(context.user_id)
            ]

        if not self.compressor.should_compress(context):
            return updates

        result: CompressionResult = self.compressor.compress(
            context, summarizer=summarizer
        )
        updates.update(result.to_updates())
        updates["preferences"] = [
            item.to_dict()
            for item in self.preference_service.applied(context.user_id)
        ]
        return updates


class CompressionScheduler:
    """把 after_turn 放到后台线程，避免摘要拖慢下一轮首 token。"""

    def __init__(
        self,
        service: MemoryService,
        *,
        max_workers: int = 1,
    ) -> None:
        self.service = service
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="rag-memory",
        )

    def submit(
        self,
        memory_context: dict | MemoryContext,
        *,
        question: str,
        answer: str,
        assistant_message_id: str = "",
        summarizer: Summarizer | None = None,
    ) -> Future:
        return self._executor.submit(
            self.service.after_turn,
            memory_context,
            question=question,
            answer=answer,
            assistant_message_id=assistant_message_id,
            summarizer=summarizer,
        )

    def shutdown(self, wait: bool = True) -> None:
        self._executor.shutdown(wait=wait)

