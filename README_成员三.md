# 成员三 · 第三阶段 / 实验四交付入口

> 分支 `phase3-member3`，基于 CNB `gwsj2026/RAG_project` 的 `main@b3022ac`（v2.0，2026-11-27）。
> 角色：成员三（检索服务），对应任务书 S3-01 ～ S3-06。

## 速览

- **实现**：`retrieval_service/`（FastAPI 独立服务）、`retrieval/vector_store.py`（Chroma HttpClient 分支）、
  `backend/app/retrieval_client.py` + `backend/app/jobs.py`（远端任务提交/轮询/回退）、
  `deploy/retrieval.Dockerfile`、`scripts/repopulate_chroma.py`、`scripts/eval_retrieval_v3.py`
- **实跑结果**：active 7 篇 → **287 vectors**，collection `kb-hash-256`；30 题 Server Hybrid
  **Recall@5 0.9667 / MRR 0.8261 / p95 22.9ms**，与 Local 一致，0 degraded；
  删 Chroma 容器重建 **287→287**；接口验收 **16/16 PASS**；
  `pytest tests` **165 passed / 1 skipped**（含 m3 15 项）；`backend/tests` **51 passed**。
- 镜像 `rag-retrieval:1.0`：**511 MB**、上下文 162.95 kB、UID 10001、healthy。

## 先看这些

1. [`docs/member3/README.md`](docs/member3/README.md) — 导航 + 最短复现命令
2. [`docs/member3/成员三-任务完成对照.md`](docs/member3/成员三-任务完成对照.md) — S3-01～S3-06 逐条验收
3. [`docs/member3/成员三-交付说明.md`](docs/member3/成员三-交付说明.md) — 架构、接口、环境变量、运行、回退、局限
4. [`docs/member3/成员三-实验报告.docx`](docs/member3/成员三-实验报告.docx) / PDF — 可并入总报告的成员三分册
5. [`docs/检索评测-v3.md`](docs/检索评测-v3.md) — 30 题复测原始表格
6. [`docs/member3/evidence/`](docs/member3/evidence/) 与 [`screenshots/`](docs/member3/screenshots/) — 原始日志与证据图

## 最短复现

```bash
docker volume create rag-chroma-data
docker run -d --name rag-chroma -p 8001:8000 -v rag-chroma-data:/data \
  -e ANONYMIZED_TELEMETRY=false chromadb/chroma:1.5.9

docker build -f deploy/retrieval.Dockerfile -t rag-retrieval:1.0 .
cp deploy/env/retrieval.env.example deploy/env/retrieval.env   # 填 32 字节随机 token
docker run -d --name rag-retrieval -p 8100:8100 \
  --add-host=host.docker.internal:host-gateway --env-file deploy/env/retrieval.env \
  -v "$PWD/data/uploads:/app/data/uploads:ro" rag-retrieval:1.0

export RETRIEVAL_SERVICE_TOKEN=...        # 与 env 相同
python scripts/repopulate_chroma.py --service-url http://localhost:8100 \
  --source knowledge_base/sample --kb-id default --reset --skip-retired
python scripts/verify_retrieval_service.py --service-url http://localhost:8100
python scripts/eval_retrieval_v3.py --service-url http://localhost:8100 --top-k 5
```

> 本机已有旧 lab4 容器，所以实测用 18010（Chroma）/18102（Docker 检索）；任务书标准端口是
> 8001 / 8100。`--skip-retired` 与第二阶段 v2 的 7 篇 active 评测口径一致；带“已废止”一起入库为
> 8 篇 / 303 chunks。本地测试依赖见 `requirements-member3-test.txt`。
