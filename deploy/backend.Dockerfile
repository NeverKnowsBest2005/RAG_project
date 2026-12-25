# ============================================================
# 后端运行镜像（S2-01）
#
# 构建上下文是仓库根目录：
#   docker build -f deploy/backend.Dockerfile -t rag-backend:3.0 .
#
# 三条云原生约束：
#   1. 多阶段：builder 只负责把依赖编译成 wheel，运行层不带 gcc / headers；
#   2. 非 root：appuser uid=10001，容器内被攻破也拿不到 root；
#   3. 自描述：HEALTHCHECK 用 python 探 /health（slim 镜像里没有 curl）。
# ============================================================

FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build
COPY backend/requirements.txt backend/requirements-platform.txt ./
RUN pip wheel --wheel-dir /wheels \
        -r requirements.txt -r requirements-platform.txt


FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app \
    APP_DATA_DIR=/app/data

# 固定 uid/gid：宿主机挂载卷时权限可预期（10001:10001）。
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --no-create-home --home-dir /app --shell /usr/sbin/nologin app

WORKDIR /app

COPY backend/requirements.txt backend/requirements-platform.txt ./
RUN --mount=type=bind,from=builder,source=/wheels,target=/wheels \
    pip install --no-index --find-links=/wheels \
        -r requirements.txt -r requirements-platform.txt \
    && rm -f requirements.txt requirements-platform.txt

# 只拷运行期需要的包：frontend、tests、docs 不进镜像。
COPY --chown=10001:10001 backend ./backend
COPY --chown=10001:10001 agent ./agent
COPY --chown=10001:10001 ingestion ./ingestion
COPY --chown=10001:10001 retrieval ./retrieval
COPY --chown=10001:10001 memory ./memory
COPY --chown=10001:10001 tools ./tools
COPY --chown=10001:10001 services ./services
COPY --chown=10001:10001 mcp_server ./mcp_server
COPY --chown=10001:10001 docs/knowledge_base ./docs/knowledge_base
COPY --chown=10001:10001 npc ./npc
COPY --chown=10001:10001 docs/skills ./docs/skills

RUN mkdir -p /app/data/uploads /app/data/audit \
    && chown -R 10001:10001 /app/data

USER 10001:10001
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=25s --retries=5 \
    CMD python -c "import urllib.request as u,sys; sys.exit(0 if u.urlopen('http://127.0.0.1:8000/health', timeout=2).status==200 else 1)"

CMD ["python", "-m", "uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
