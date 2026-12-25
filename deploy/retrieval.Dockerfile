# 成员三 · rag-retrieval:1.0
# 构建（仓库根为 context）：
#   docker build -f deploy/retrieval.Dockerfile -t rag-retrieval:1.0 .
# 运行：
#   docker run -d --name rag-retrieval -p 8100:8100 \
#     --env-file deploy/env/retrieval.env rag-retrieval:1.0
#
# 只拷 retrieval/ ingestion/ retrieval_service/ 与种子 knowledge_base；
# 不装 torch / sentence-transformers / onnxruntime，主路径使用 hash-256。

FROM python:3.12-slim AS builder
ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PIP_INDEX_URL=${PIP_INDEX_URL}
WORKDIR /build
COPY requirements-retrieval.txt ./
RUN pip wheel --wheel-dir /wheels -r requirements-retrieval.txt

FROM python:3.12-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/tmp/rag-retrieval \
    CHROMA_MODE=server \
    CHROMA_SERVER_VERSION=1.5.9
WORKDIR /app

# 非 root（UID/GID 10001）+ 不创建登录 shell
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home --home-dir /app --shell /usr/sbin/nologin app \
 && mkdir -p /tmp/rag-retrieval && chown app:app /tmp/rag-retrieval

COPY --from=builder /wheels /tmp/wheels
COPY requirements-retrieval.txt ./
RUN pip install --no-index --find-links=/tmp/wheels -r requirements-retrieval.txt \
 && rm -rf /tmp/wheels

COPY --chown=app:app ingestion/ ./ingestion/
COPY --chown=app:app retrieval/ ./retrieval/
COPY --chown=app:app retrieval_service/ ./retrieval_service/
COPY --chown=app:app docs/knowledge_base/ ./docs/knowledge_base/

USER app
EXPOSE 8100
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/health', timeout=3).read()"
CMD ["python", "-m", "retrieval_service"]
