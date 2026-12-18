"""测试启动前强制走 Mock，保证不依赖外网与密钥。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# 让测试在任意工作目录下都能导入后端包（仓库根 / backend 目录两种启动方式都支持）
_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

os.environ["LLM_API_KEY"] = ""
os.environ["FORCE_MOCK"] = "1"
os.environ["MOCK_DELAY_MS"] = "0"
os.environ["MOCK_TOOL_CALL"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client(tmp_path_factory):
    # 隔离测试数据：v1 测试不落盘到仓库的 data/，避免上次运行残留污染下次检索。
    # 检索在 data 为空时会自动回退只读的 sample KB（knowledge_base/sample）。
    data_dir = tmp_path_factory.mktemp("rag-data")
    os.environ["APP_DATA_DIR"] = str(data_dir)
    get_settings.cache_clear()
    from app.config import get_upload_settings

    get_upload_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
