"""知识库入库子模块（v2 · 成员二）。

对外只需要三样东西：

    from backend.app.kb.router import router          # FastAPI 路由，挂到 app 上
    from backend.app.kb.pipeline import IngestPipeline # 入库流水线（脚本/后台任务用）
    from backend.app.kb.config import get_kb_config    # KB_* 配置

目录职责
--------
    config.py       环境变量 → 不可变配置
    safety.py       文件名清洗、路径穿越防护、大小/类型校验
    parser.py       md/txt/docx/pdf → 纯文本（带页码）
    chunker.py      可配置切块 + 行号 + 稳定 chunk_id
    embedding.py    OpenAI 兼容 /embeddings + 离线 hash 兜底
    vectorstore.py  Chroma 持久化集合的写入/删除
    store.py        manifest.json（原子写）+ 上传文件目录
    pipeline.py     上面这些的编排与状态机
    router.py       HTTP 接口
"""
