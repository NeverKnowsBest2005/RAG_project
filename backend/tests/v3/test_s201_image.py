"""S2-01 镜像构建产物测试（不需要 Docker 也能跑）。

镜像本身要 ``docker build`` 才能验证，但“有没有多阶段、是不是 root、
有没有 HEALTHCHECK、会不会把密钥打进上下文”这些**可以静态断言**。
真正的 build + run 由 ``scripts/verify_member2.sh`` 负责。
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DOCKERFILE = REPO_ROOT / "deploy" / "backend.Dockerfile"
DOCKERIGNORE = REPO_ROOT / ".dockerignore"
ENV_EXAMPLE = REPO_ROOT / "deploy" / "env" / "backend.env.example"


def _dockerfile() -> str:
    assert DOCKERFILE.is_file(), "缺少 deploy/backend.Dockerfile"
    return DOCKERFILE.read_text(encoding="utf-8")


def test_multi_stage_build() -> None:
    """两阶段：builder 装 wheel，runtime 只装 wheel。"""
    text = _dockerfile()
    stages = re.findall(r"^FROM\s+\S+(?:\s+AS\s+(\w+))?", text, flags=re.MULTILINE)
    assert len(stages) == 2, f"应为两阶段构建，实际 {stages}"
    assert stages[0] == "builder"
    # runtime 阶段可通过 COPY --from=builder 或构建期 bind mount 复用 builder 的 wheel；
    # 后者不会把 /wheels 写进最终镜像层，同样满足“runtime 只装 wheel、不带编译工具”的约束。
    assert (
        "COPY --from=builder /wheels" in text
        or "--mount=type=bind,from=builder,source=/wheels" in text
    ), "runtime 阶段应复用 builder 的 /wheels"
    assert "--no-index --find-links=/wheels" in text
    assert "pip wheel" in text


def test_runs_as_non_root() -> None:
    """uid 固定 10001，且最后一行 USER 之后不再有 root 操作。"""
    text = _dockerfile()
    assert "useradd --uid 10001" in text
    users = re.findall(r"^USER\s+(\S+)", text, flags=re.MULTILINE)
    assert users, "缺少 USER 指令"
    assert users[-1].startswith("10001"), f"最终用户应为 10001，实际 {users[-1]}"


def test_healthcheck_hits_health_endpoint() -> None:
    """slim 镜像没有 curl，健康检查必须用 python 探针。"""
    text = _dockerfile()
    assert "HEALTHCHECK" in text
    block = text.split("HEALTHCHECK --interval", 1)[1]
    assert "/health" in block
    assert "urllib.request" in block
    # slim 镜像没有 curl，探针必须用 python
    assert "curl" not in block


def test_image_does_not_copy_tests_or_frontend() -> None:
    """镜像只装运行期包，测试与前端不进生产镜像。"""
    copies = re.findall(r"^COPY\s+(?!--from)(.+)$", _dockerfile(), flags=re.MULTILINE)
    joined = " ".join(copies)
    for forbidden in ("tests", "frontend", "docs", "deploy"):
        assert f"./{forbidden}" not in joined, f"不应 COPY ./{forbidden}"


def test_dockerignore_excludes_secrets_and_venv() -> None:
    assert DOCKERIGNORE.is_file(), "缺少根目录 .dockerignore"
    lines = {
        line.strip()
        for line in DOCKERIGNORE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }
    for pattern in (".env", ".venv", "data", "*.db", ".git"):
        assert pattern in lines, f".dockerignore 缺少 {pattern}"


def test_env_example_covers_all_new_variables() -> None:
    """契约 §7.2 的 14 个新增变量，示例文件必须全有。"""
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    required = [
        "AUTH_MODE",
        "JWT_SECRET",
        "ACCESS_TOKEN_TTL_MIN",
        "LDAP_URL",
        "LDAP_BASE_DN",
        "LDAP_BIND_TEMPLATE",
        "LDAP_TIMEOUT",
        "LDAP_ADMIN_GROUP",
        "LDAP_ROLE_MAP",
        "TOTP_ISSUER",
        "TOTP_WINDOW",
        "TOTP_MAX_FAILS",
        "TOTP_LOCK_MIN",
        "DB_BACKEND",
        "STORAGE_BACKEND",
    ]
    missing = [name for name in required if not re.search(rf"^{name}=", text, re.MULTILINE)]
    assert not missing, f"env 示例缺少：{missing}"


def test_env_example_secret_is_placeholder() -> None:
    """示例文件里的密钥必须是占位符，不能是看起来能用的真值。"""
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    secret = re.search(r"^JWT_SECRET=(.*)$", text, flags=re.MULTILINE).group(1)
    assert "change-me" in secret, "JWT_SECRET 示例必须是占位符"
