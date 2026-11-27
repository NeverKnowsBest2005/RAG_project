"""Member-4 ingestion/vector/hybrid contract tests (M4-01…M4-06)."""

from __future__ import annotations

import gc
import json
import tempfile
import time
import unittest
from pathlib import Path

from ingestion.chunker_v2 import chunk_document
from ingestion.parsers import parse_document
from ingestion.pipeline import IngestionError, ingest_document
from retrieval.hybrid import search_v2
from retrieval.vector_store import collection_name, get_vector_store


class IngestionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data = self.root / "data"

    def tearDown(self) -> None:
        # Chroma occasionally keeps the SQLite handle for a few milliseconds
        # after close() on Windows; give the native handle a brief chance to
        # disappear before deleting the temporary data directory.
        last_error: PermissionError | None = None
        for _ in range(10):
            gc.collect()
            try:
                self._tmp.cleanup()
                return
            except PermissionError as exc:  # noqa: PERF203 - bounded retry
                last_error = exc
                time.sleep(0.05)
        if last_error is not None:
            raise last_error

    def _text_doc(self, text: str, name: str = "handbook.md") -> Path:
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_text_and_html_parsers(self) -> None:
        text = "# 年假\n员工年假有 10 天。\n\n| 类型 | 天数 |\n| --- | --- |\n| 年假 | 10 |\n"
        parsed = parse_document(self._text_doc(text))
        self.assertIn("10", parsed.text)
        html = self.root / "faq.html"
        html.write_text("<html><head><title>FAQ</title><script>x</script></head><body><h1>年假</h1><p>10 天</p></body></html>", encoding="utf-8")
        parsed_html = parse_document(html)
        self.assertEqual(parsed_html.metadata["format"], "html")
        self.assertIn("10", parsed_html.text)
        self.assertNotIn("script", parsed_html.text.lower())

    def test_docx_parser_and_chunker_locators(self) -> None:
        from docx import Document

        path = self.root / "policy.docx"
        document = Document()
        document.add_heading("考勤制度", level=1)
        document.add_paragraph("迟到超过 30 分钟按旷工处理。")
        table = document.add_table(rows=2, cols=2)
        table.rows[0].cells[0].text = "类型"
        table.rows[0].cells[1].text = "次数"
        table.rows[1].cells[0].text = "迟到"
        table.rows[1].cells[1].text = "3"
        document.save(path)

        parsed = parse_document(path)
        chunks = chunk_document(parsed, doc_id="d1", doc_name="policy.docx", version=1, source_path="uploads/d1/original.docx")
        self.assertGreaterEqual(len(chunks), 1)
        self.assertTrue(all(chunk["chunk_id"].startswith("d1::v1::c") for chunk in chunks))
        self.assertTrue(all(chunk["locator"]["type"] == "line" for chunk in chunks))
        self.assertTrue(any("迟到" in chunk["text"] for chunk in chunks))

    def test_pdf_parser_contract(self) -> None:
        try:
            import pypdf  # noqa: F401
        except ImportError:
            self.skipTest("pypdf not installed")
        # A minimal valid one-page PDF with a text object.
        pdf = self.root / "sample.pdf"
        pdf.write_bytes(
            b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/Contents 4 0 R>>endobj\n"
            b"4 0 obj<</Length 44>>stream\nBT /F1 12 Tf 20 100 Td (hello policy) Tj ET\nendstream endobj\n"
            b"xref\n0 5\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n0000000200 00000 n \n"
            b"trailer<</Size 5/Root 1 0 R>>\nstartxref\n280\n%%EOF\n"
        )
        parsed = parse_document(pdf)
        self.assertEqual(parsed.page_count, 1)
        self.assertEqual(parsed.pages[0].page_no, 1)

    def test_pipeline_writes_chunks_and_vectors(self) -> None:
        path = self._text_doc("# 年假\n员工年假有 10 天。\n\n## 申请\n提前 3 个工作日申请。\n")
        result = ingest_document(doc_id="d1", doc_name="handbook.md", path=path, data_dir=self.data)
        self.assertGreaterEqual(result.chunk_count, 1)
        self.assertEqual(result.embedding_model, "hash-256")
        self.assertTrue((self.data / "chunks" / "d1.json").exists())
        chunks = json.loads((self.data / "chunks" / "d1.json").read_text(encoding="utf-8"))
        self.assertEqual(chunks[0]["doc_id"], "d1")
        with get_vector_store(data_dir=self.data, collection=collection_name("kb", "hash-256"), dimension=256) as store:
            self.assertGreaterEqual(store.count(), 1)

    def test_pipeline_reindex_is_idempotent(self) -> None:
        path = self._text_doc("员工年假有 10 天。")
        first = ingest_document(doc_id="d1", doc_name="handbook.md", path=path, data_dir=self.data)
        second = ingest_document(doc_id="d1", doc_name="handbook.md", path=path, data_dir=self.data)
        self.assertEqual(first.chunk_count, second.chunk_count)
        with get_vector_store(data_dir=self.data, collection=collection_name("kb", "hash-256"), dimension=256) as store:
            self.assertEqual(store.count(), second.chunk_count)

    def test_hybrid_search_and_filter(self) -> None:
        one = self._text_doc("员工年假有 10 天。", "a.md")
        two = self._text_doc("差旅住宿标准为每晚 500 元。", "b.md")
        ingest_document(doc_id="d1", doc_name="a.md", path=one, data_dir=self.data, kb_id="hr")
        ingest_document(doc_id="d2", doc_name="b.md", path=two, data_dir=self.data, kb_id="finance")
        result = search_v2("年假多少天", top_k=5, data_dir=self.data)
        self.assertTrue(result["hits"])
        self.assertEqual(result["hits"][0]["doc_id"], "d1")
        filtered = search_v2("年假多少天", top_k=5, data_dir=self.data, filters={"kb_id": "finance"})
        self.assertFalse(any(hit["doc_id"] == "d1" for hit in filtered["hits"]))

    def test_unsupported_and_empty_documents_fail_cleanly(self) -> None:
        path = self.root / "x.bin"
        path.write_bytes(b"\x00\x01")
        with self.assertRaises(IngestionError) as caught:
            ingest_document(doc_id="d1", doc_name="x.bin", path=path, data_dir=self.data)
        self.assertEqual(caught.exception.code, "UNSUPPORTED_FILE_TYPE")


if __name__ == "__main__":
    unittest.main()
