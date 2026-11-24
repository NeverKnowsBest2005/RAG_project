# 给成员三：入库数据与 Chroma 检索约定（v2）

> 维护人：成员二。这是**写入侧**交给**检索侧**的数据契约，两边必须一致。
> 你只读，不写；删除/重建由我提供的 HTTP 接口负责。

---

## 1. 边界

| 我（成员二）负责 | 你（成员三）负责 |
|---|---|
| 上传校验、解析、切块、embedding | Chroma 相似度检索、top-k、元数据过滤 |
| 写/删 collection 里的向量 | 读 collection、把结果转成 `hits[]` |
| `manifest.json` 里的文档状态 | 感知"索引不可用/空结果"并返回稳定错误结构 |
| `chunk_id`、metadata 的生成规则 | 原样透传给 Agent，不改名不裁剪 |

---

## 2. 集合与存储位置

| 项目 | 值 |
|---|---|
| 客户端 | `chromadb.PersistentClient(path=<KB_DATA_DIR>/chroma)` |
| 默认路径 | `data/kb/chroma`（仓库相对，已被 `.gitignore` 忽略） |
| 集合名 | `KB_COLLECTION`，默认 `kb_chunks`（**必须读同一个环境变量**） |
| 距离度量 | `cosine`（建集合时已指定 `{"hnsw": {"space": "cosine"}}`） |
| 持久化 | 本地磁盘，重启后仍在；进程重启不需要重新入库 |

> 切记：你用 `PersistentClient` 打开同一个目录即可，**不要 `delete_collection` 或另建同名集合**。

---

## 3. 写入的数据长什么样

```python
collection.upsert(
    ids=[chunk.chunk_id, ...],              # 主键
    embeddings=[[...], ...],                # L2 归一化后的向量
    documents=[chunk.text, ...],            # 片段原文（契约里的 text）
    metadatas=[{...}, ...],                 # 见下表
)
```

### 3.1 `chunk_id` 规则

```
<doc_name>::c<4 位序号>      例：04-考勤管理制度.md::c0003
```

* 由文件名 + 片段序号构成，**同一文件同一套切块参数，跑两次完全一致**（契约 §9.1 的确定性要求）；
* `doc_name` 在同一知识库里唯一：同名文件重传 = 同一篇文档的新版本，旧向量会被先删后写；
* 因此 `ids` 天然唯一，可直接用 `upsert` 幂等重建。

### 3.2 metadata 字段（全部是标量，`None` 字段会被省略）

| 字段 | 类型 | 示例 | 说明 |
|---|---|---|---|
| `doc_id` | str | `d-3f2a9c11b0de` | 文档稳定 ID，**按它删除整篇** |
| `doc_name` | str | `04-考勤管理制度.md` | 原始文件名（含扩展名） |
| `chunk_id` | str | `04-考勤管理制度.md::c0003` | 与 `ids` 相同，便于过滤/排查 |
| `chunk_index` | int | `3` | 文档内序号，0 起 |
| `source_path` | str | `data/kb/uploads/04-考勤管理制度.md` | 仓库相对路径，引用可追溯的锚点 |
| `start_line` | int | `91` | 片段起始行号，**1 起** |
| `end_line` | int | `104` | 片段结束行号 |
| `status` | str | `active` / `deprecated` | 来自文档 front matter，**必须过滤 deprecated** |
| `content_hash` | str | `9f2c1ab7d0e4` | 片段内容摘要，去重/排查用 |
| `file_type` | str | `md` / `txt` / `pdf` / `docx` | 解析类型 |
| `page` | int | `3` | **仅 PDF 有**，1 起页码；其它类型没有这个键 |

### 3.3 向量维度

* 由 embedding 后端决定（`openai` 协议取决于模型，`hash` 由 `KB_HASH_DIM` 决定，默认 512）；
* **写入和查询必须是同一个模型**，否则维度不一致会直接报错；
* 想复用同一套配置，直接调用：

```python
from backend.app.kb.config import get_kb_config
from backend.app.kb.embedding import get_embedder

cfg = get_kb_config()
embedder = get_embedder(cfg)          # 与入库时同一个 provider/model
query_vector = embedder.embed(["年假 天数"])[0]
```

> 如果成员三的代码在 `retrieval/` 包内、不方便 import backend，也**必须**读同样的
> `KB_EMBEDDING_PROVIDER / KB_EMBEDDING_BASE_URL / KB_EMBEDDING_MODEL / KB_HASH_DIM`
> 四个变量，否则查出来的向量和库里不是同一个空间。

---

## 4. 查询示例

```python
import chromadb
from chromadb.config import Settings

client = chromadb.PersistentClient(
    path="data/kb/chroma",
    settings=Settings(anonymized_telemetry=False),
)
collection = client.get_collection("kb_chunks")     # 只读场景用 get_collection

result = collection.query(
    query_embeddings=[query_vector],                # list[list[float]]
    n_results=5,
    where={"status": "active"},                     # 契约 §9.1：废止文档不得进 hits
    include=["documents", "metadatas", "distances"],
)
```

返回：

```python
{
  "ids": [["04-考勤管理制度.md::c0006", ...]],
  "documents": [["### 7.2 系统故障 …", ...]],
  "metadatas": [[{"doc_id": "...", "doc_name": "...", "start_line": 167, ...}]],
  "distances": [[0.1123, ...]],                     # cosine 距离，越小越近
}
```

### 4.1 分数换算（契约要求 score ∈ [0,1] 且越大越相关）

```python
score = max(0.0, min(1.0, 1.0 - distance))          # 向量已归一化，cosine 距离 ∈ [0,2]
```

### 4.2 转成 `hits[]`（契约 §9 的 7 个字段 + end_line）

| hit 字段 | 来源 |
|---|---|
| `chunk_id` | `metadatas[i]["chunk_id"]`（或 `ids[i]`，两者相同） |
| `doc_name` | `metadatas[i]["doc_name"]` |
| `chunk_index` | `metadatas[i]["chunk_index"]` |
| `score` | `1 - distances[i]`，裁剪到 `[0,1]`，保留 4 位小数 |
| `text` | `documents[i]` |
| `source_path` | `metadatas[i]["source_path"]` |
| `start_line` | `metadatas[i]["start_line"]` |
| `end_line` | `metadatas[i]["end_line"]` |
| `page` | `metadatas[i].get("page")`，没有就不传（不要填 0） |

> `ref_id` **不要在这里加**，它由成员五的 `_CitationBook` 统一编号。

---

## 5. 空结果与异常

| 情况 | 期望行为 |
|---|---|
| 集合为空 | 返回 `{"hits": [], ...}`，不抛异常 |
| 没有命中（`ids[0]` 为空） | 同上，`hit_count=0` |
| 索引目录不存在 / chromadb 未安装 | 返回 `ok=False` + `RETRIEVAL_ERROR`/`KB_INDEX_UNAVAILABLE`，**不要让异常冒到 SSE 层** |
| 维度不一致 | 记日志并返回空 `hits`（多半是换了 embedding 模型但没重建索引） |

现有 `tools/function_calling.py` 已经保证 `execute_tool` 永不抛异常，你只要保证
`hits` 字段完整、分数在区间内即可。

---

## 6. 删除 / 重建（不用你写）

| 场景 | 谁做 | 接口/方法 |
|---|---|---|
| 用户删除文档 | 成员二 | `DELETE /api/kb/documents/{doc_id}` → 先删向量再删文件与记录 |
| 重建某篇索引 | 成员二 | `POST /api/kb/documents/{doc_id}/reindex` |
| 批量导入示例库 | 成员二 | `python -m backend.scripts.ingest_kb` |

删除时按 `where={"doc_id": ...}` 精确删，不会影响其它文档。

---

## 7. 自查命令（30 秒确认数据对不对）

```bash
# 1) 入库：看到 ready + 块数就对了
python -m backend.scripts.ingest_kb --pattern "*.md"

# 2) 直查 Chroma，确认 metadata 与分数
python - <<'PY'
from backend.app.kb.config import get_kb_config
from backend.app.kb.embedding import get_embedder
from backend.app.kb.vectorstore import ChromaStore

cfg = get_kb_config()
col = ChromaStore(cfg)._ensure_collection()
vec = get_embedder(cfg).embed(["员工年假有几天"])[0]
got = col.query(query_embeddings=[vec], n_results=3,
                include=["documents", "metadatas", "distances"])
for meta, text, dist in zip(got["metadatas"][0], got["documents"][0], got["distances"][0]):
    print(round(1 - dist, 4), meta["doc_name"], meta["start_line"], meta["status"], text[:30])
PY
```

---

## 8. 已知坑（按踩坑概率排序）

1. **集合名不一致**：你用 `kb_chunks`、我用改过的 `KB_COLLECTION`，结果永远是空 hits。统一读环境变量。
2. **embedding 模型不一致**：库里是 1024 维、查询用 512 维 → 直接报维度错误或全 0 分。
3. **忘了过滤 `status`**：`knowledge_base/sample/06-员工手册-2021版-已废止.md` 会排得很靠前，E2E-06 会挂。
4. **把 distance 当 score**：cosine 距离越小越相关，必须 `1 - distance`。
5. **`page` 字段**：只有 PDF 有，`metadatas[i]["page"]` 用下标会 KeyError，用 `.get()`。
6. **metadata 里塞 None**：Chroma 会拒绝写入；我方写入时已过滤，你只读不受影响。
7. **hash 兜底不是语义检索**：`KB_EMBEDDING_PROVIDER=hash` 只用于离线联调/单测，验收演示请配真实 embedding 接口，否则相关性问题会算到你头上（`GET /api/kb/stats` 里 `embedding.remote` 为 `false` 就说明在用兜底）。
