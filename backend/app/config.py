"""配置层：全项目唯一读取环境变量的地方。

优先级：显式环境变量 > 供应商预设默认值 > 代码兜底值。
所有可变项都收敛在这里，其他模块只允许通过 get_settings() 读取。
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

from .providers import resolve

#: 后端根目录（backend/app/config.py 往上一级），.env 默认放在这里。
BACKEND_ROOT = Path(__file__).resolve().parents[1]
#: 仓库根目录；兼容把 .env 放在仓库根目录的开发习惯。
REPO_ROOT = BACKEND_ROOT.parent


def load_env_file() -> None:
    """加载 .env：优先 backend/.env，其次仓库根目录，再次当前工作目录。"""
    for candidate in (BACKEND_ROOT / ".env", REPO_ROOT / ".env", Path.cwd() / ".env"):
        if candidate.is_file():
            load_dotenv(candidate, override=False)
            return
    load_dotenv()

MIN_PYTHON = (3, 10)
MIN_PYDANTIC = (2, 5)

DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173",
    "http://localhost:3000",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:3000",
)

MODE_REAL = "real"
MODE_MOCK = "mock"
MODE_FORCED_MOCK = "forced_mock"


def _warn(message: str) -> None:
    """配置类问题在启动阶段就要让人看见，直接打印而不是走日志。"""
    print(f"[配置警告] {message}")


def _raw(name: str) -> str | None:
    value = os.getenv(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _raw_int(name: str, default: int) -> int:
    raw = _raw(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        _warn(f"{name}={raw!r} 不是合法整数，已使用默认值 {default}")
        return default


def _raw_float(name: str, default: float, *aliases: str) -> float:
    raw = _raw(name)
    used_name = name
    if raw is None:
        for alias in aliases:
            raw = _raw(alias)
            if raw is not None:
                used_name = alias
                break
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        _warn(f"{used_name}={raw!r} 不是合法数字，已使用默认值 {default}")
        return default


def _raw_bool(name: str, default: bool) -> bool:
    raw = _raw(name)
    if raw is None:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


def _parse_origins(raw: str | None) -> list[str]:
    if not raw:
        return list(DEFAULT_CORS_ORIGINS)
    origins = [item.strip() for item in raw.split(",") if item.strip()]
    return origins or list(DEFAULT_CORS_ORIGINS)


@dataclass(frozen=True)
class Settings:
    """一次进程生命周期内不变的运行配置。"""

    provider: str
    base_url: str
    model: str
    api_key: str
    supports_tools: bool
    chat_path: str
    timeout: float
    max_tokens: int
    temperature: float
    max_history_turns: int
    mock_delay_ms: int
    mock_tool_call: bool
    force_mock: bool
    host: str
    port: int
    cors_origins: list[str]
    log_level: str

    @property
    def has_key(self) -> bool:
        return bool(self.api_key)

    @property
    def mode(self) -> str:
        if self.force_mock:
            return MODE_FORCED_MOCK
        return MODE_REAL if self.has_key else MODE_MOCK

    @property
    def is_mock(self) -> bool:
        return self.mode != MODE_REAL

    @property
    def endpoint(self) -> str:
        if not self.base_url:
            return ""
        return f"{self.base_url}{self.chat_path}"


def build_settings() -> Settings:
    """从 .env 与环境变量构造 Settings，并做边界值校正。"""
    load_env_file()

    provider_raw = _raw("LLM_PROVIDER") or "deepseek"
    resolved = resolve(
        provider_raw,
        base_url_override=_raw("LLM_BASE_URL"),
        model_override=_raw("LLM_MODEL"),
    )

    if not resolved.is_known:
        _warn(
            f"未知供应商 LLM_PROVIDER={provider_raw!r}，已回落到通用 OpenAI 兼容配置；"
            "请同时设置 LLM_BASE_URL 与 LLM_MODEL。"
        )
    if not resolved.base_url:
        _warn("未配置 LLM_BASE_URL，真实模式将无法调用模型（当前会自动走 Mock）。")
    if not resolved.model:
        _warn("未配置 LLM_MODEL，真实模式将无法调用模型（当前会自动走 Mock）。")

    api_key = _raw("LLM_API_KEY") or _raw(resolved.key_env) or ""

    timeout = _raw_float("LLM_TIMEOUT_SECONDS", 60.0, "LLM_TIMEOUT")
    if timeout <= 0:
        _warn(f"LLM_TIMEOUT={timeout} 不合理，已回落到 60")
        timeout = 60.0

    max_tokens = _raw_int("LLM_MAX_TOKENS", 1024)
    if max_tokens <= 0:
        _warn(f"LLM_MAX_TOKENS={max_tokens} 不合理，已回落到 1024")
        max_tokens = 1024

    temperature = _raw_float("LLM_TEMPERATURE", 0.3)
    if not 0.0 <= temperature <= 2.0:
        _warn(f"LLM_TEMPERATURE={temperature} 超出 [0, 2]，已收敛到 0.3")
        temperature = 0.3

    max_history_turns = _raw_int("MAX_HISTORY_TURNS", 10)
    if max_history_turns < 0:
        _warn(f"MAX_HISTORY_TURNS={max_history_turns} 不能为负，已重置为 10")
        max_history_turns = 10

    mock_delay_ms = _raw_int("MOCK_DELAY_MS", 20)
    if mock_delay_ms < 0:
        mock_delay_ms = 0

    port = _raw_int("APP_PORT", 8000)
    if not 1 <= port <= 65535:
        _warn(f"APP_PORT={port} 超出范围，已回落到 8000")
        port = 8000

    return Settings(
        provider=resolved.name,
        base_url=resolved.base_url,
        model=resolved.model,
        api_key=api_key,
        supports_tools=resolved.supports_tools,
        chat_path=resolved.chat_path,
        timeout=timeout,
        max_tokens=max_tokens,
        temperature=temperature,
        max_history_turns=max_history_turns,
        mock_delay_ms=mock_delay_ms,
        mock_tool_call=_raw_bool("MOCK_TOOL_CALL", False),
        force_mock=_raw_bool("FORCE_MOCK", False),
        host=_raw("APP_HOST") or "0.0.0.0",
        port=port,
        cors_origins=_parse_origins(_raw("CORS_ALLOW_ORIGINS") or _raw("CORS_ORIGINS")),
        log_level=(_raw("LOG_LEVEL") or "INFO").upper(),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """全局配置单例。测试中可用 get_settings.cache_clear() 重置。"""
    return build_settings()


def mask_key(key: str) -> str:
    """密钥脱敏：只保留前 4 后 4 位。"""
    if not key:
        return "(未配置)"
    if len(key) <= 8:
        return "*" * len(key)
    return f"{key[:4]}***{key[-4:]}"


def describe_effective_config(settings: Settings | None = None) -> dict[str, str]:
    """返回可直接打印的生效配置（密钥已脱敏）。"""
    cfg = settings or get_settings()
    return {
        "Python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "模式": cfg.mode,
        "供应商": cfg.provider,
        "接口地址": cfg.endpoint or "(未配置)",
        "模型": cfg.model or "(未配置)",
        "密钥": mask_key(cfg.api_key),
        "超时(秒)": f"{cfg.timeout:g}",
        "最大 token": str(cfg.max_tokens),
        "温度": f"{cfg.temperature:g}",
        "最大历史轮数": str(cfg.max_history_turns),
        "CORS": ", ".join(cfg.cors_origins),
        "监听": f"{cfg.host}:{cfg.port}",
    }


def check_python_version() -> None:
    """启动前的版本断言：不满足就直接退出并给出可操作提示。"""
    if sys.version_info >= MIN_PYTHON:
        return
    current = ".".join(str(part) for part in sys.version_info[:3])
    required = ".".join(str(part) for part in MIN_PYTHON)
    sys.exit(
        f"[启动失败] 本项目要求 Python {required} 及以上，当前为 {current}。\n"
        f"建议：python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt"
    )


def check_dependency_versions() -> None:
    """依赖主版本自检，避免装了 pydantic v1 后报一堆难懂的错。"""
    try:
        import pydantic
    except ImportError:
        sys.exit("[启动失败] 未安装 pydantic，请先执行 pip install -r requirements.txt")

    version = getattr(pydantic, "VERSION", "0")
    try:
        major, minor = (int(part) for part in version.split(".")[:2])
    except ValueError:
        return

    if (major, minor) < MIN_PYDANTIC:
        sys.exit(
            f"[启动失败] 本项目要求 pydantic>=2.5，当前为 {version}。\n"
            "建议：pip install -U 'pydantic>=2.5,<3.0'"
        )


# ============================================================
# v2 平台层（成员二）：上传落盘与 SQLite 路径
# ============================================================

DEFAULT_ALLOWED_EXT = (".md", ".txt", ".pdf", ".docx", ".html", ".htm")


@dataclass(frozen=True)
class UploadSettings:
    data_dir: Path
    upload_dir: Path
    db_path: Path
    max_file_mb: int
    allowed_ext: tuple[str, ...]

    @property
    def max_file_bytes(self) -> int:
        return self.max_file_mb * 1024 * 1024


def _parse_exts(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return DEFAULT_ALLOWED_EXT
    exts = []
    for item in raw.replace(";", ",").split(","):
        item = item.strip().lower()
        if not item:
            continue
        suffix = item if item.startswith(".") else f".{item}"
        if suffix not in exts:
            exts.append(suffix)
    return tuple(exts) or DEFAULT_ALLOWED_EXT


def build_upload_settings() -> UploadSettings:
    load_env_file()
    data_dir = Path(_raw("APP_DATA_DIR") or "data").expanduser()
    if not data_dir.is_absolute():
        data_dir = REPO_ROOT / data_dir
    data_dir = data_dir.resolve()

    max_mb = _raw_int("UPLOAD_MAX_MB", 50)
    if max_mb <= 0:
        _warn(f"UPLOAD_MAX_MB={max_mb} 不合理，已回落到 50")
        max_mb = 50

    return UploadSettings(
        data_dir=data_dir,
        upload_dir=data_dir / "uploads",
        db_path=data_dir / "app.db",
        max_file_mb=max_mb,
        allowed_ext=_parse_exts(_raw("UPLOAD_ALLOWED_EXT")),
    )


@lru_cache(maxsize=1)
def get_upload_settings() -> UploadSettings:
    return build_upload_settings()
