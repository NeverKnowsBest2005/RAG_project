# 知识库处理与朴素检索（成员四）

企业知识库的读取、切分与检索。对外只暴露一个函数。

---

## 1. 快速使用

```python
from retrieval.searcher import search

result = search("员工累计工作满 1 年不满 10 年的，带薪年假是几天？", top_k=5)

for hit in result["hits"]:
    print(hit["score"], hit["doc_name"], "第", hit["start_line"], "行")
```

```python
{
    "query": "员工累计工作满 1 年不满 10 年的，带薪年假是几天？",
    "top_k": 5,
    "hits": [
        {
            "chunk_id":    "01-员工手册-2024版.md::c0003",
            "doc_name":    "01-员工手册-2024版.md",
            "chunk_index": 3,
            "score":       0.9564,
            "text":        "员工累计工作满 1 年不满 10 年的，享有带薪年假 5 个工作日；……",
            "source_path": "docs/knowledge_base/sample/01-员工手册-2024版.md",
            "start_line":  44
        }
    ],
    "elapsed_ms": 0
}
```

字段定义见 [docs/接口规范.md §9](../docs/接口规范.md)。

---

## 2. 目录

```
retrieval/
├── loader.py       # 目录解析、front matter、读文件
├── chunker.py      # v1 切分（按空行 + 句子边界，220 字）
├── index.py        # 分词 + 打分
├── searcher.py     # v1 search + search_v2 转发
├── hybrid.py       # BM25 + 向量检索、过滤、降级
├── vector_store.py # Chroma / JSON 向量后端
└── selfcheck.py    # 自检脚本

ingestion/
├── parsers/        # PDF/DOCX/MD/TXT/HTML
├── chunker_v2.py   # 480 字 + 60 overlap，页码/行号/表格
├── embedding.py    # hash/BGE/OpenAI + 缓存
└── pipeline.py     # 解析→分块→向量化→upsert
```

---

## 3. 知识库目录怎么定

优先级：**显式参数 > 环境变量 `KB_DIR` > 默认 `docs/knowledge_base/sample`**。

```python
search("年假")                                  # 用 KB_DIR 或默认
search("年假", kb_dir="docs/knowledge_base/sample")  # 显式指定
search("年假", kb_dir=None)                     # 与省略等价
```

两条硬规则（都踩过坑，见 [检查结果](../docs/给成员四-检查结果.md)）：

1. **相对路径按仓库根目录解析，不依赖进程 cwd。**
   后端是从 `backend` 启动的；如果按 cwd 解析，`docs/knowledge_base/sample`
   会找不到，索引为空，表现是"服务正常但永远答'知识库中暂无相关信息'"。
2. **目录不存在时打 WARNING，不静默返回空。**
   静默失败是这类 bug 最难排查的原因。

`source_path` 由**实际目录**算出来：在仓库内给仓库相对路径（正斜杠），
在仓库外退回绝对路径。所以换知识库目录时引用依然指向正确文件。

---

## 4. 切分策略

| 参数 | 值 | 说明 |
|---|---|---|
| `MAX_CHUNK_CHARS` | 220 | 单个片段字符上限 |

流程：

1. 按**空行**切成块；front matter 丢弃（只是元数据）
2. 超过 220 字符的块，按 `。；！？` 切成句子再累计，**保证句子不被腰斩**
3. 相邻小块合并到不超过上限，避免碎片过多
4. 片段文本 = 原文的**逐字切片**，`start_line` 由字符偏移算出

第 4 步是关键：引用文本天然是原文子串、行号天然准确，
"引用真实、可追溯"这条验收标准才能被自动验证。

> 220 这个值是按当前 8 篇制度文档的段落长度调的。文档换成段落更长的类型时，
> 建议调到 300~500 并重跑 `python -m retrieval.selfcheck`。

---

## 5. 分词

中文按**二元组（bigram）**切，英文/数字按词切：

```
"员工年假"  → ["员工", "工年", "年假"]
"2024 版"   → ["2024", "版"]
```

**为什么用二元组而不是 jieba**：

- 零依赖，不用引入分词库和词典
- 对未登录词（新制度名、缩写）鲁棒
- 显存/CPU 开销可忽略，8 篇文档毫秒级建索引

代价是索引项比词级多约 1.5 倍，且没有词性信息。对这个规模完全够用。

---

## 6. 打分

现在是 **IDF 加权的查询覆盖率 + 轻微 tf 加成**：

```
score = Σ_{t∈query} idf(t)·(1 + 0.25·ln tf(t))   /   Σ_{t∈query} idf(t)
```

- 分母是"查询里所有词的 idf 之和"，所以分数天然落在 `[0, 1]`
- 没在词表里出现的词给较高 idf —— 问知识库里没有的东西会明显拉低分数，
  这样 Agent 的 `RETRIEVAL_MIN_SCORE` 阈值才能把"不相关"识别出来
- `idf(t) = ln(1 + N / (1 + df(t)))`

**这不是标准 BM25。** 标准 BM25 是：

```
score = Σ idf(t) · tf·(k1+1) / (tf + k1·(1 - b + b·|d|/avgdl))
```

**为什么暂时没换**：23 条验收用例的阈值是照现在这套调出来的，直接替换会让
`RETRIEVAL_MIN_SCORE` 的判断边界整体偏移，需要重新标定。

**如果要做，建议这样做**（这也是答辩时的加分项）：

1. 新开一个 `ChunkIndex.bm25()`，保留旧实现
2. 用 `python -m retrieval.selfcheck` 加一组 `b ∈ {0, 0.75, 1.0}` 的对比，
   记录 6 条 ground-truth 用例的命中率和 MRR
3. 选参数、写进 README、再切默认实现

答辩被问"检索算法怎么设计的"时，一张参数对比表比代码本身更有说服力。

---

## 7. 怎么加文档 / 换库

**加文档**：把 `.md` / `.txt` 放进 `docs/knowledge_base/sample/`，
记得写 front matter：

```markdown
---
doc_id: HR-009
status: active
department: 人力资源部
---
```

`status: deprecated` 的文档**在检索阶段就会被过滤**，不会出现在 `hits` 里
（`test_E2E_06 版本冲突` 测的就是这个）。

**换库**：设环境变量 `KB_DIR`，或调用时传 `kb_dir=`。
索引按目录缓存，换目录会自动建新索引；改了同一目录下的文件后调
`retrieval.searcher.reset_cache()` 让它重建。

---

## 8. 自检

```bash
cd RAG_project
python -m retrieval.selfcheck
```

输出 15 项检查，分三组：

| 组 | 内容 |
|---|---|
| 基本检索 | 能否召回、首条对不对、是否命中关键原文 |
| 契约 | 字段是否正好 7 个、是否降序、已废止是否过滤、`source_path`/`start_line` 是否真实、`chunk_id` 是否确定性 |
| 路径健壮性 | cwd 无关、`kb_dir=None`、`KB_DIR` 环境变量、`source_path` 跟随 `kb_dir`、目录不存在不崩 |

退出码 0 表示全过。**改完检索代码后跑这一条就够了**，
它比肉眼看输出快得多。

---

## 9. 已知限制

| 限制 | 原因 | 影响 |
|---|---|---|
| 同义词/缩写召回弱（OKR ↔ 目标与关键成果） | 纯字面匹配，无向量 | 换个说法可能检索不到 |
| 多跳问题容易只命中一份文档 | 字面匹配，top-K 可能被单文档垄断 | 复杂问题只答一半 |
| 表格内容召回不稳定 | 切分以段落为单位 | 附表类信息可能查不到 |
| 一个请求扫全部片段 | 未建倒排表 | 当前 59 个片段 0.03ms；文档量上千后需换倒排索引 |

前三条是朴素检索的固有边界，已记录在
[测试报告模板](../docs/测试报告模板.md) 的"已知限制"章节，不参与本阶段验收。

---

## 10. v2：解析、向量与混合检索

v1 `search()` 保持原行为不变；v2 从 `retrieval.searcher.search_v2` 进入：

```python
from retrieval.searcher import search_v2

result = search_v2(
    "年假多少天",
    top_k=5,
    data_dir="data",
    kb_id="default",
    mode="hybrid",       # hybrid | bm25 | vector
    filters={"mime": "text/markdown"},
)
```

数据流：

```
上传文件 → ingestion.parsers.parse_document
        → ingestion.chunker_v2.chunk_document
        → ingestion.embedding.get_embedding_provider
        → retrieval.vector_store.get_vector_store
        → ingestion.pipeline.ingest_document
        → retrieval.hybrid.search_v2
```

- 新 chunk_id 为 `{doc_id}::v{version}::cNNNN`；旧 `{doc_name}::cNNNN` 继续由 v1 检索使用。
- 向量 collection 名带 provider 指纹（默认 `hash-256`），换模型不会污染旧集合。
- 默认 `backend=auto`：有 `chromadb` 用 Chroma，否则回退 `data/vectors/*.json`，并在 `IngestResult` 里报告 `fallback=true`。
- Chroma 客户端在每次入库/检索后调用 `close()` 释放 Windows 文件句柄；大文档 upsert 按 4000 条分批，避免 Chroma 5461 上限。
- `search_v2` 在当前 hash 向量下采用 **BM25 优先、向量兜底**；向量不可用时返回 `fallback=true`/`fallback_reason`，不会抛异常。

评测与限制见 [docs/检索评测-v2.md](../docs/检索评测-v2.md)。
