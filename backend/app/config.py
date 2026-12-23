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
    # 第三阶段（成员三）：检索服务客户端。默认 local 等价第二阶段行为。
    retrieval_backend: str
    retrieval_service_url: str
    retrieval_service_token: str
    retrieval_timeout_seconds: float
    retrieval_retries: int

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
        retrieval_backend=(_raw("RETRIEVAL_BACKEND") or "local").lower(),
        retrieval_service_url=(_raw("RETRIEVAL_SERVICE_URL") or "").rstrip("/"),
        retrieval_service_token=_raw("RETRIEVAL_SERVICE_TOKEN") or "",
        retrieval_timeout_seconds=_raw_float("RETRIEVAL_TIMEOUT_SECONDS", 10.0),
        retrieval_retries=max(0, _raw_int("RETRIEVAL_RETRIES", 2)),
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
        "检索后端": cfg.retrieval_backend,
        "检索地址": cfg.retrieval_service_url or "(进程内 local)",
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


# ============================================================
# v3 平台层（成员二 S2-02/04/05/06/07）
#
# 12-Factor III：所有可变配置只从这里读，代码里不出现主机名、口令、密钥。
# 优先级：os.environ > .env > 代码默认值。
# load_dotenv(override=False) 保证进程里已有的环境变量不会被 .env 覆盖，
# 这正是容器场景要的：镜像里的 .env 只作本地兜底，docker run -e 永远优先。
# ============================================================

DB_BACKENDS = ("sqlite", "mysql")
STORAGE_BACKENDS = ("local", "s3")
AUTH_MODES = ("off", "ldap")

DEFAULT_S3_BUCKET = "rag-uploads"

#: 契约 §7.3 角色映射：admin 由 LDAP_ADMIN_GROUP 单独命中且优先；
#: 这里给 kb_admin / editor 的默认组映射，未命中回落 employee。
DEFAULT_LDAP_ROLE_MAP = {
    "cn=rag-kb-admin": "kb_admin",
    "cn=rag-editor": "editor",
}


class StartupConfigError(RuntimeError):
    """启动期配置非法。

    宁可让容器起不来，也不要带着空 JWT_SECRET 跑起来——后者会在演示时
    变成“任何人都能签 token”的静默漏洞。
    """


@dataclass(frozen=True)
class PlatformSettings:
    # 数据层
    db_backend: str
    mysql_host: str
    mysql_port: int
    mysql_user: str
    mysql_password: str
    mysql_database: str
    mysql_connect_timeout: int
    mysql_max_retries: int
    # 缓存（阶段四 Redis；留空=进程内）
    redis_url: str
    # 对象存储
    storage_backend: str
    s3_endpoint: str
    s3_access_key: str
    s3_secret_key: str
    s3_bucket: str
    s3_region: str
    s3_secure: bool
    # 认证
    auth_mode: str
    jwt_secret: str
    access_token_ttl_min: int
    ldap_url: str
    ldap_base_dn: str
    ldap_bind_template: str
    ldap_bind_dn: str
    ldap_bind_password: str
    ldap_timeout: float
    ldap_admin_group: str
    ldap_role_map: dict[str, str]
    totp_issuer: str
    totp_window: int
    totp_max_fails: int
    totp_lock_min: int
    totp_enc_key: str

    @property
    def auth_enabled(self) -> bool:
        return self.auth_mode != "off"

    @property
    def mysql_dsn(self) -> str:
        """脱敏 DSN，只用于日志。"""
        return (
            f"mysql://{self.mysql_user}@{self.mysql_host}:{self.mysql_port}"
            f"/{self.mysql_database}"
        )


def _raw_json_map(name: str) -> dict[str, str]:
    raw = _raw(name)
    if not raw:
        return {}
    import json

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        _warn(f"{name} 不是合法 JSON，已忽略")
        return {}
    if not isinstance(data, dict):
        _warn(f"{name} 必须是对象（组 DN → 角色），已忽略")
        return {}
    return {str(key): str(value) for key, value in data.items()}


def build_platform_settings() -> PlatformSettings:
    load_env_file()

    db_backend = (_raw("DB_BACKEND") or "sqlite").lower()
    storage_backend = (_raw("STORAGE_BACKEND") or "local").lower()
    auth_mode = (_raw("AUTH_MODE") or "off").lower()

    return PlatformSettings(
        db_backend=db_backend,
        mysql_host=_raw("MYSQL_HOST") or "127.0.0.1",
        mysql_port=_raw_int("MYSQL_PORT", 3306),
        mysql_user=_raw("MYSQL_USER") or "rag",
        mysql_password=_raw("MYSQL_PASSWORD") or "",
        mysql_database=_raw("MYSQL_DATABASE") or "rag",
        mysql_connect_timeout=_raw_int("MYSQL_CONNECT_TIMEOUT", 3),
        mysql_max_retries=max(1, _raw_int("MYSQL_MAX_RETRIES", 5)),
        redis_url=_raw("REDIS_URL") or "",
        storage_backend=storage_backend,
        s3_endpoint=_raw("S3_ENDPOINT") or "",
        s3_access_key=_raw("S3_ACCESS_KEY") or "",
        s3_secret_key=_raw("S3_SECRET_KEY") or "",
        s3_bucket=_raw("S3_BUCKET") or DEFAULT_S3_BUCKET,
        s3_region=_raw("S3_REGION") or "us-east-1",
        s3_secure=_raw_bool("S3_SECURE", False),
        auth_mode=auth_mode,
        jwt_secret=_raw("JWT_SECRET") or "",
        access_token_ttl_min=_raw_int("ACCESS_TOKEN_TTL_MIN", 480),
        ldap_url=_raw("LDAP_URL") or "",
        ldap_base_dn=_raw("LDAP_BASE_DN") or "",
        ldap_bind_template=_raw("LDAP_BIND_TEMPLATE") or "uid={username},{base_dn}",
        ldap_bind_dn=_raw("LDAP_BIND_DN") or "",
        ldap_bind_password=_raw("LDAP_BIND_PASSWORD") or "",
        ldap_timeout=_raw_float("LDAP_TIMEOUT", 3.0),
        ldap_admin_group=_raw("LDAP_ADMIN_GROUP") or "",
        ldap_role_map=_raw_json_map("LDAP_ROLE_MAP") or dict(DEFAULT_LDAP_ROLE_MAP),
        totp_issuer=_raw("TOTP_ISSUER") or "RAG-Platform",
        totp_window=max(0, _raw_int("TOTP_WINDOW", 1)),
        totp_max_fails=max(1, _raw_int("TOTP_MAX_FAILS", 5)),
        totp_lock_min=max(1, _raw_int("TOTP_LOCK_MIN", 15)),
        totp_enc_key=_raw("TOTP_ENC_KEY") or "",
    )


@lru_cache(maxsize=1)
def get_platform_settings() -> PlatformSettings:
    return build_platform_settings()


def validate_startup(cfg: PlatformSettings | None = None) -> None:
    """启动自检：把所有非法配置一次性报出来，而不是一个个试。"""
    cfg = cfg or get_platform_settings()
    errors: list[str] = []

    if cfg.db_backend not in DB_BACKENDS:
        errors.append(f"DB_BACKEND={cfg.db_backend!r} 非法，只能是 {DB_BACKENDS}")
    if cfg.storage_backend not in STORAGE_BACKENDS:
        errors.append(
            f"STORAGE_BACKEND={cfg.storage_backend!r} 非法，只能是 {STORAGE_BACKENDS}"
        )
    if cfg.auth_mode not in AUTH_MODES:
        errors.append(f"AUTH_MODE={cfg.auth_mode!r} 非法，只能是 {AUTH_MODES}")

    if cfg.db_backend == "mysql":
        if not cfg.mysql_host:
            errors.append("DB_BACKEND=mysql 时必须配置 MYSQL_HOST")
        if not cfg.mysql_database:
            errors.append("DB_BACKEND=mysql 时必须配置 MYSQL_DATABASE")
        if not cfg.mysql_user:
            errors.append("DB_BACKEND=mysql 时必须配置 MYSQL_USER")

    if cfg.storage_backend == "s3":
        if not cfg.s3_endpoint:
            errors.append("STORAGE_BACKEND=s3 时必须配置 S3_ENDPOINT")
        if not cfg.s3_bucket:
            errors.append("STORAGE_BACKEND=s3 时必须配置 S3_BUCKET")

    if cfg.auth_enabled:
        # 契约 §7.2：JWT_SECRET 漏配直接启动失败，不允许默认值兜底。
        if not cfg.jwt_secret:
            errors.append(
                "AUTH_MODE=ldap 时必须配置 JWT_SECRET（32 字节随机串），"
                "禁止使用默认值兜底"
            )
        elif len(cfg.jwt_secret.encode("utf-8")) < 32:
            errors.append(
                f"JWT_SECRET 过短（{len(cfg.jwt_secret.encode('utf-8'))} 字节），"
                "至少 32 字节（计划 §7.2 要求 32 字节随机串）"
            )
        if not cfg.ldap_url:
            errors.append("AUTH_MODE=ldap 时必须配置 LDAP_URL")
        if not cfg.ldap_base_dn:
            errors.append("AUTH_MODE=ldap 时必须配置 LDAP_BASE_DN")
        if "{username}" not in cfg.ldap_bind_template:
            errors.append("LDAP_BIND_TEMPLATE 必须包含 {username} 占位符")
    else:
        if not cfg.jwt_secret:
            # off 模式允许无密钥，但要让人看见“这不是生产配置”。
            _warn("AUTH_MODE=off 且未配置 JWT_SECRET：仅可用于本地调试与回归测试")

    if errors:
        raise StartupConfigError(
            "[启动失败] 配置自检未通过：\n- " + "\n- ".join(errors)
        )


def describe_platform_config(cfg: PlatformSettings | None = None) -> dict[str, str]:
    """启动日志用的生效配置（不含任何密钥明文）。"""
    cfg = cfg or get_platform_settings()
    return {
        "数据后端": cfg.db_backend if cfg.db_backend == "sqlite" else cfg.mysql_dsn,
        "存储后端": cfg.storage_backend
        + (f" ({cfg.s3_endpoint}/{cfg.s3_bucket})" if cfg.storage_backend == "s3" else ""),
        "认证模式": cfg.auth_mode,
        "Redis 缓存": "已配置" if cfg.redis_url else "(未配置，进程内)",
        "JWT 密钥": "已配置" if cfg.jwt_secret else "(未配置)",
        "LDAP": cfg.ldap_url or "(未配置)",
    }
