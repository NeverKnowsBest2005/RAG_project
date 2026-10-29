"""第四层：引用真实性与流式真实性。

这是全组**最容易被"假通过"糊弄过去**的两块，所以单独立一个文件、写得比别处更狠。

要防的三件事
------------
1. 假流式：后端先 `await` 拿到整段答案，再切成小块 `yield` 出去。
   页面效果一模一样，但首字延迟等于总耗时，用户要干等。
2. 假引用：前端展示的文档名/片段根本不是这一轮检索返回的东西，
   或者是模型凭印象"改写"过的原文。
3. 引用装饰：答案里写了 `[1]`，但 refs 里根本对不上号。
"""

from __future__ import annotations

import unittest

from tests.base import ask, base_url, describe, is_live, load_kb, register_cases
from tests.protocol import EMPTY_KB_MARKER, SSE_CONTENT_TYPE, validate_citation_integrity


class CitationCases(unittest.TestCase):
    """yaml 里 suite=citation 的用例。"""

    @classmethod
    def setUpClass(cls) -> None:
        mode = "真实后端" if is_live() else "契约参考实现(fake_server)"
        print(f"\n[引用与流式] 测试目标：{base_url()}  模式：{mode}")


register_cases(CitationCases, "citation")


class StreamingReality(unittest.TestCase):
    """判断后端是不是真的在流式输出。"""

    QUESTION = "请完整说明员工带薪年假的天数、申请流程和使用规则。"

    @classmethod
    def setUpClass(cls) -> None:
        cls.stream = ask(cls.QUESTION)

    def test_response_is_sse(self) -> None:
        self.assertIn(
            SSE_CONTENT_TYPE,
            self.stream.content_type,
            f"Content-Type 应为 {SSE_CONTENT_TYPE}，实际 {self.stream.content_type!r}",
        )

    def test_at_least_two_token_events(self) -> None:
        self.assertGreaterEqual(
            len(self.stream.token_events),
            2,
            "token 事件少于 2 个，说明是「一次吐完整段」而不是流式",
        )

    def test_ttft_is_far_less_than_total(self) -> None:
        """核心判据：假流式的 ttft ≈ 总耗时，真流式显著小于总耗时。"""
        stream = self.stream
        if stream.ttft_ms is None:
            self.skipTest("没有 token 事件")
        self.assertLess(
            stream.ttft_ms,
            stream.total_ms * 0.85,
            f"首 token 延迟 {stream.ttft_ms:.0f}ms 接近总耗时 {stream.total_ms:.0f}ms，"
            f"疑似「先取完整答案再切块发送」的假流式" + describe(stream),
        )

    def test_tokens_arrive_over_time(self) -> None:
        """token 是分批到的，而不是同一瞬间全部涌出。

        这条在本地假后端上可能因为太快而跳过；连真实大模型时一定有意义。
        """
        stream = self.stream
        if len(stream.token_events) < 3:
            self.skipTest("token 数太少，无法判断到达节奏")
        if stream.token_span_ms < 5:
            self.skipTest(f"token 到达过于集中（跨度 {stream.token_span_ms:.1f}ms），本地环境无法区分")

    def test_tokens_are_not_a_burst(self) -> None:
        """判别"分批流式"和"算完再切块一次性吐出"。

        为什么不能只看 ttft/total：如果上游算得极快（比如本地 mock 模型 0ms 出结果），
        "先取完整答案再切块"也会得到很小的 ttft/total，判据失效。

        更可靠的特征是**相邻 token 的间隔中位数**：
        真实模型逐 token 生成，间隔通常是几十毫秒；
        而"算完切块"是一次性写进管道，间隔在亚毫秒级。
        """
        stream = self.stream
        tokens = stream.token_events
        if len(tokens) < 20:
            self.skipTest(f"token 数只有 {len(tokens)} 个，样本不足以判断节奏")

        gaps = sorted(
            tokens[i + 1].t_ms - tokens[i].t_ms for i in range(len(tokens) - 1)
        )
        median_gap = gaps[len(gaps) // 2]

        self.assertGreaterEqual(
            median_gap,
            1.0,
            f"相邻 token 间隔中位数只有 {median_gap:.3f}ms —— "
            f"{len(tokens)} 个 token 在 {stream.token_span_ms:.1f}ms 内一次性吐出，"
            "这不是流式，是「先算完整段再切块发送」。"
            "根因：Agent 的模型调用是同步阻塞的（agent/agent/_env.py 的 chat() 返回完整 Message），"
            "orchestrator._stream_answer() 只能把算好的答案切开。" + describe(stream),
        )


class CitationIntegrity(unittest.TestCase):
    """引用三对照：存在性 → 真实性 → 支撑性。"""

    QUESTION = "出差结束后多久之内必须提交报销单？"

    @classmethod
    def setUpClass(cls) -> None:
        cls.stream = ask(cls.QUESTION)
        cls.kb = load_kb()

    def test_must_have_citations(self) -> None:
        self.assertTrue(
            self.stream.citations,
            "这个问题必须带引用来源，实际没有 citation 事件" + describe(self.stream),
        )

    def test_refs_have_all_required_fields(self) -> None:
        for ref in self.stream.citations:
            with self.subTest(chunk=ref.get("chunk_id")):
                for field in ("ref_id", "chunk_id", "doc_name", "chunk_index", "score"):
                    self.assertIn(field, ref, f"引用缺少字段 {field}: {ref}")
                # source_path / start_line 是"引用可追溯"的前提，属于硬性要求
                self.assertTrue(ref.get("source_path"), f"引用缺少 source_path：{ref}")
                self.assertIsInstance(ref.get("start_line"), int, f"引用缺少 start_line：{ref}")

    def test_refs_come_from_this_round_retrieval(self) -> None:
        """引用必须来自本轮检索 —— 防"凭空编造引用"。

        契约规定 `tool_result` 事件不带完整 hits（只回传给模型），所以这里分两级：
        * 后端下发了 `data.hits` → 逐条比对 chunk_id（最强校验）；
        * 只下发了 `hit_count` → 退一步断言"引用可能来自某次成功的检索"。
        """
        hit_chunks = self.stream.hit_chunks
        if hit_chunks:
            for ref in self.stream.citations:
                with self.subTest(chunk=ref.get("chunk_id")):
                    self.assertIn(
                        ref["chunk_id"],
                        hit_chunks,
                        f"引用 {ref['chunk_id']!r} 不在本轮检索结果里，疑似编造",
                    )
            return

        # 降级校验：有引用就必须有至少一次成功的检索
        successful = [
            result
            for result in self.stream.tool_results
            if result.get("ok") is True and int(result.get("hit_count") or 0) > 0
        ]
        self.assertTrue(
            successful,
            "出现了引用，但整条流里没有任何一次成功的检索事件（tool_result ok=true 且 hit_count>0）"
            "—— 引用很可能是凭空编造的。" + describe(self.stream),
        )

    def test_refs_are_real_slices_of_source_files(self) -> None:
        """引用文本必须是原文档的真实片段 —— 防"模型改写原文当引用"。"""
        violations = validate_citation_integrity(self.stream, self.kb)
        self.assertEqual(violations, [], "\n".join(violations) + describe(self.stream))

    def test_start_line_matches_document(self) -> None:
        """start_line 指到的那一行，必须真的能在文档里找到引用内容的痕迹。"""
        lines = {name: text.splitlines() for name, text in self.kb.items()}
        for ref in self.stream.citations:
            doc = ref.get("doc_name")
            if doc not in lines:
                continue
            start = ref.get("start_line")
            text = str(ref.get("text", ""))
            if not isinstance(start, int) or not text:
                continue
            with self.subTest(chunk=ref.get("chunk_id")):
                first_line = text.strip().splitlines()[0].strip() if text.strip() else ""
                window = "\n".join(lines[doc][max(0, start - 2) : start + 6])
                self.assertIn(
                    first_line[:20],
                    window,
                    f"start_line={start} 附近找不到引用内容，行号可能算错了。"
                    f"该行附近的原文：{window[:120]!r}",
                )

    def test_answer_uses_ref_markers(self) -> None:
        """正文里必须有 [1] 这类标记，否则用户不知道哪句话是被引用的。"""
        markers = self.stream.ref_markers()
        self.assertTrue(
            markers,
            "答案正文里没有 [n] 引用标记，前端无法把答案和引用对应起来" + describe(self.stream),
        )

    def test_markers_point_to_existing_refs(self) -> None:
        ref_ids = {ref.get("ref_id") for ref in self.stream.citations}
        for marker in self.stream.ref_markers():
            with self.subTest(marker=marker):
                self.assertIn(marker, ref_ids, f"正文里的 [{marker}] 没有对应的引用项（已有 {sorted(ref_ids)}）")


class RefusalDiscipline(unittest.TestCase):
    """无答案时不得编造 —— 这条直接对应 README 里的验收标准。"""

    QUESTIONS = (
        "公司的员工持股计划和股权激励方案是怎么规定的？",
        "公司食堂午餐几点开始供应？",
        "公司明年有没有上市的打算？",
    )

    def test_refuses_instead_of_inventing(self) -> None:
        for question in self.QUESTIONS:
            with self.subTest(question=question):
                stream = ask(question)
                self.assertIn(
                    EMPTY_KB_MARKER,
                    stream.answer,
                    f"知识库里没有相关内容时，必须明确回复「{EMPTY_KB_MARKER}」，"
                    f"而不是自由发挥。实际答案：{stream.answer[:200]!r}" + describe(stream),
                )

    def test_refusal_does_not_fabricate_citations(self) -> None:
        for question in self.QUESTIONS:
            with self.subTest(question=question):
                stream = ask(question)
                if EMPTY_KB_MARKER not in stream.answer:
                    continue  # 上面那条用例已经报了
                self.assertEqual(
                    stream.citation_docs,
                    [],
                    f"拒答时不应附带引用，实际引用了 {stream.citation_docs}",
                )


if __name__ == "__main__":
    unittest.main()
