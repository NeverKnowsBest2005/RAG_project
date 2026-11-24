# 成员二 · 第二版改动说明

在原有问答后端上新增**平台层**：文档上传与管理、入库任务记录、会话、偏好、健康检查。解析、分块、向量化由其他模块负责，本轮未实现。

## 1. 代码结构

```
backend/app/platform/          # 本次新增的全部代码
├── db.py                      # SQLite：建表 + 文档/版本/任务/会话/消息/偏好读写
└── routers/
    ├── documents.py           # 上传、列表、详情、删除、重建、内容、原文件
    ├── jobs.py                # 任务查询
    ├── sessions.py            # 会话与消息
    └── preferences.py         # 用户偏好

backend/.env.example           # 配置模板（新增 APP_DATA_DIR / UPLOAD_MAX_MB / UPLOAD_ALLOWED_EXT）
backend/app/config.py          # 新增 UploadSettings
backend/app/main.py            # 挂 4 个路由、启动建表、/health 增加子状态
backend/requirements.txt       # 新增 python-multipart
backend/tests/test_v2_platform.py  # 10 条路由测试
```

## 2. 新增接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/documents` | 上传，`202`；同 `kb_id` 内容重复返回 `200` |
| GET | `/api/documents` | 列表：`kb_id / status / q / limit / offset`，默认排除已删 |
| GET | `/api/documents/{doc_id}` | 详情 + 最新任务 |
| DELETE | `/api/documents/{doc_id}` | 软删 + 删原文，`202` |
| POST | `/api/documents/{doc_id}/reindex` | 重置状态并新建任务，`202` |
| GET | `/api/documents/{doc_id}/content` | 按 `around_line` 返回上下文，前后 8 行、上限 200 行 |
| GET | `/api/documents/{doc_id}/file` | 原文件内联预览 |
| GET | `/api/jobs/{job_id}` | 任务阶段、进度、重试次数、错误 |
| GET/POST | `/api/sessions` | 会话列表 / 新建 |
| PATCH/DELETE | `/api/sessions/{session_id}` | 重命名 / 软删 |
| GET | `/api/sessions/{session_id}/messages` | 消息分页 |
| GET | `/api/users/{user_id}/preferences` | 偏好列表 |
| PUT/DELETE | `/api/users/{user_id}/preferences/{key}` | 写入 / 删除 |

身份用请求头 `X-User-Id`，缺省 `demo-user`（非鉴权边界）。错误体统一 `{"error": {"code", "message"}}`。

上传响应示例：

```json
{
  "doc_id": "doc_1A2B3C4D5E",
  "kb_id": "default",
  "doc_name": "员工手册.pdf",
  "mime": "application/pdf",
  "size_bytes": 123456,
  "sha256": "9f2c...",
  "version": 1,
  "status": "queued",
  "chunk_count": 0,
  "embedding_model": null,
  "created_at": "2026-11-24T21:15:00+08:00",
  "updated_at": "2026-11-24T21:15:00+08:00",
  "job": {"job_id": "job_6F7G8H9I0J", "stage": "queued", "progress": 0},
  "error": null
}
```

## 3. 数据库

`data/app.db`（SQLite，WAL）：

| 表 | 用途 |
|---|---|
| `documents` | 文档元数据、状态、块数 |
| `document_versions` | 版本号、sha256、原文路径 |
| `ingest_jobs` | 任务阶段、进度、重试、错误 |
| `sessions` / `messages` | 会话与消息 |
| `preferences` | 用户偏好 |
| `schema_meta` | schema 版本 |

上传流程：先写 `data/uploads/.tmp/*.part` → 校验类型/大小 → `data/uploads/{doc_id}/original.{ext}` → 同一事务写入文档、版本、任务三行。

## 4. 错误码

`UNSUPPORTED_FILE_TYPE`(415)、`FILE_TOO_LARGE`(413)、`EMPTY_DOCUMENT`(400)、`DOC_NOT_FOUND`(404)、`JOB_NOT_FOUND`(404)、`SESSION_NOT_FOUND`(404)、`PREFERENCE_INVALID`(400)、`INVALID_PARAMS`(400)。

偏好 key 白名单：`answer_style`、`format`、`language`、`detail_level`、`department`，值长度 ≤ 200。

## 5. 配置

```ini
APP_DATA_DIR=data
UPLOAD_MAX_MB=50
# UPLOAD_ALLOWED_EXT=.md,.txt,.pdf,.docx,.html
```

## 6. 测试

```powershell
python -m pip install -r backend/requirements.txt
python -m uvicorn backend.app.main:app --port 8000
cd backend; python -m pytest -q
```

结果：`42 passed, 1 failed`。失败项 `test_stream_event_order` 是原有问题（main 分支同样失败），与本次改动无关。

手测：

```powershell
curl.exe -F "file=@knowledge_base/sample/04-考勤管理制度.md" "http://127.0.0.1:8000/api/documents"
curl.exe "http://127.0.0.1:8000/api/documents?limit=5"
curl.exe "http://127.0.0.1:8000/api/documents/<doc_id>/content?around_line=20"
```

## 7. 本轮未完成

| 项 | 原因 |
|---|---|
| 入库任务队列（阶段推进、进度、重试、启动恢复） | 依赖解析模块的 `ingest_document()` 签名 |
| 删除时清理向量 | 向量库由检索模块维护 |
| `/content` 的 `page` 参数、PDF/DOCX 文本提取 | 依赖解析模块 |
| SSE 记忆桥接（`memory` 事件、消息落库） | 依赖记忆模块的上下文结构 |

对应现状：任务会停在 `queued`；`/file` 不做 `ready` 限制（否则当前没有可预览文档）；`/health` 的 `vector_store`、`mcp` 固定为 `disabled`。
