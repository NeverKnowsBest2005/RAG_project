# 成员三交付索引（第三阶段 / 实验四）

> 角色：成员三 · 检索服务（S3-01 ～ S3-06，13 人日）
> 基线：CNB `gwsj2026/RAG_project` `main@b3022ac`（v2.0，2026-11-27）；工作分支 `phase3-member3`
> 环境：macOS 15.7.5 / Apple M4 / Docker Desktop 29.9.3；Python 3.12（镜像）+ Python 3.14.7（宿主测试）

## 先看什么

| 想看什么 | 打开 |
|---|---|
| 我做了什么、接口/配置/运行/回退/局限 | [`成员三-交付说明.md`](成员三-交付说明.md) |
| 可直接并入小组总报告的正文 | [`成员三-实验报告.md`](成员三-实验报告.md) / [`成员三-实验报告.docx`](成员三-实验报告.docx) |
| S3-01～S3-06 逐条完成情况 | [`成员三-任务完成对照.md`](成员三-任务完成对照.md) |
| 30 题复测指标 | [`../检索评测-v3.md`](../检索评测-v3.md) |
| 原始命令输出 | [`evidence/`](evidence/) |
| 8 张证据图 | [`screenshots/`](screenshots/) |

## 核心数字（本机真实运行）

| 项目 | 实测 |
|---|---|
| 检索镜像 | `rag-retrieval:1.0`，**511 MB**，构建上下文 **162.95 kB**，目标 <600 MB |
| 运行身份 | `uid=10001(app)`，非 root；Docker HEALTHCHECK → `healthy` |
| Chroma | `chromadb/chroma:1.5.9` 独立容器 + `m3-chroma-data` 卷 |
| 重灌（active 语料） | 7 篇 active → **287 个向量片段**；collection `kb-hash-256` |
| 30 题复测 | Server Hybrid **Recall@5 = 0.9667，MRR = 0.8261，p95 = 22.9 ms**，0 degraded |
| 与 Local 对比 | Local Hybrid 0.9667 / 0.8261 / 23.9 ms；指标完全一致（未重写算法） |
| 持久化 | 删除重建 Chroma 容器：**287 → 287，7 → 7** |
| 接口验收 | **16/16 PASS** |
| 回归测试 | 顶层 `pytest tests` **165 passed, 1 skipped**；`backend/tests` **51 passed**；unittest：**Ran 151, OK (skipped=1)** |
| 成员三新增测试 | `tests/m3/` **15 项**（含真 Chroma 1.5.9 集成） |

> 第二阶段 v2 的检索评测基线是 Recall@5 0.9667 / MRR 0.8261（BM25-first）；
> 本次仅验证迁移后不下降，没有把 hash 向量包装成“算法提升”。既有 v2 报告也明确写了
> “相对 BM25 提升 ≥10% 未达成”的边界。

## 最短复现（任务书标准端口）

```bash
# 1) Chroma Server 1.5.9 + 持久卷
docker volume create rag-chroma-data
docker run -d --name rag-chroma -p 8001:8000 \
  -v rag-chroma-data:/data -e ANONYMIZED_TELEMETRY=false \
  chromadb/chroma:1.5.9

# 2) 构建（仓库根为 context）；国内网络可加 --build-arg PIP_INDEX_URL=...
docker build -f deploy/retrieval.Dockerfile -t rag-retrieval:1.0 .

# 3) 填 token，起服务
cp deploy/env/retrieval.env.example deploy/env/retrieval.env
docker run -d --name rag-retrieval -p 8100:8100 \
  --add-host=host.docker.internal:host-gateway \
  --env-file deploy/env/retrieval.env \
  -v "$PWD/data/uploads:/app/data/uploads:ro" \
  rag-retrieval:1.0

# 4) 重灌 active 语料（与第二阶段 30 题评测同口径），验收、复测
export RETRIEVAL_SERVICE_TOKEN='与 env 中相同'
python scripts/repopulate_chroma.py --service-url http://localhost:8100 \
  --source knowledge_base/sample --kb-id default --reset --skip-retired
python scripts/verify_retrieval_service.py --service-url http://localhost:8100
python scripts/eval_retrieval_v3.py --service-url http://localhost:8100 --top-k 5
```

> 本机 18010 / 18102 是本机已有的测试端口（避免覆盖旧 lab 容器）：Chroma 18010→8000，
> 查询容器 18102→8100；生产/任务书命令使用 8001 / 8100，容器内监听不变。
> `--skip-retired` 跳过“已废止”文档，才与第二阶段 `scripts/eval_retrieval.py` 的 7 篇 active 口径一致；
> 如果要把已废止版本也入向量库，则 8 篇 / 303 chunks。

## 一句话

**「检索从后端进程里拆出来，成为 `rag-retrieval:1.0` 的独立容器；向量库从本地 persistent
迁到 Chroma Server 1.5.9 + Docker Volume；算法沿用 `search_v2`，30 题指标不降、p95 22.9ms、
可 `RETRIEVAL_BACKEND=local` 一键回退。」**
