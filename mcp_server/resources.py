"""MCP 资源：``kb://documents/{doc_id}``（M3-04）。"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import unquote, urlparse

RESOURCE_TEMPLATE = "kb://documents/{doc_id}"


def _parse_doc_id(uri: str) -> str | None:
    parsed = urlparse(uri)
    if parsed.scheme != "kb" or parsed.netloc != "documents":
        return None
    path = parsed.path.lstrip("/")
    return unquote(path) or None


def list_resources(limit: int = 50) -> list[dict[str, Any]]:
    try:
        from backend.app.db import init_db, list_documents

        init_db()
        items, _ = list_documents(status="ready", limit=max(1, min(limit, 200)), offset=0)
    except Exception:
        return []

    resources = []
    for item in items:
        doc_id = str(item.get("doc_id") or "")
        if not doc_id:
            continue
        resources.append(
            {
                "uri": f"kb://documents/{doc_id}",
                "name": str(item.get("doc_name") or doc_id),
                "description": f"知识库文档 {item.get('doc_name') or doc_id}",
                "mimeType": "application/json",
            }
        )
    return resources


def list_resource_templates() -> list[dict[str, Any]]:
    return [
        {
            "uriTemplate": RESOURCE_TEMPLATE,
            "name": "知识库文档",
            "description": "按 doc_id 读取已入库文档的元数据与分块",
            "mimeType": "application/json",
        }
    ]


def read_resource(uri: str, context: dict[str, Any]) -> dict[str, Any]:
    doc_id = _parse_doc_id(uri)
    if not doc_id:
        raise ValueError(f"不支持的资源 URI：{uri}")

    from tools.function_calling import execute_tool_v2

    result = execute_tool_v2(
        "kb_get_document",
        {"doc_id": doc_id},
        context={**context, "tool_backend": "local"},
    )
    if result.get("ok") is not True:
        error = result.get("error") or {}
        raise ValueError(str(error.get("message") or "读取文档失败"))

    return {
        "contents": [
            {
                "uri": uri,
                "mimeType": "application/json",
                "text": json.dumps(result.get("data", {}), ensure_ascii=False),
            }
        ]
    }
