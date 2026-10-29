# 前端（成员一：前端页面开发）

企业知识库问答系统的前端，Vue 3 + Vite。

> 本目录已由成员六从 `RAG_test/RAG_project-feat-rag-frontend` 整合进主仓库，
> 并在整合时修复了 3 个阻塞级 bug（见文末「整合记录」）。

---

## 1. 为什么双击 `index.html` 打不开

这是 **Vue 单文件组件（`.vue`）+ ES module** 工程，`index.html` 里只有：

```html
<div id="app"></div>
<script type="module" src="/src/main.js"></script>
```

双击打开走的是 `file://` 协议，会失败两次：

1. `/src/main.js` 这种绝对路径在本地会被解析成 `C:\src\main.js` → 404
2. 就算路径对了，浏览器也不认识 `.vue` 语法，必须由 Vite 先编译

**`dist/index.html` 也一样不能双击**——浏览器禁止 `file://` 下加载 ES module（CORS 限制）。

**结论：必须起服务。** 见下一节。

---

## 2. 快速开始

### 环境要求

| 依赖 | 版本 |
|---|---|
| Node.js | ≥ 18（开发环境 v24.21.0，含 npm 11.20） |
| 包管理器 | npm（仓库内提供 `package-lock.json`） |

### 开发模式（日常用这个，改代码即时热更新）

```bash
cd frontend
npm install
npm run dev
```

浏览器打开 **http://localhost:5173**

> 依赖已随仓库安装在 `node_modules/`（`node_modules` 本身不入库）。
> 换机器或改过 `package.json` 之后，先跑一次 `npm install`。

### 看构建产物

```bash
npm run build          # 产物在 dist/
cd dist && python -m http.server 8080
```

然后打开 http://localhost:8080 。**不要双击 `dist/index.html`**，原因见第 1 节。

---

## 3. 连哪个后端

由 `frontend/.env` 里的 `VITE_API_BASE` 决定，**切换后端只改这一行**：

```
VITE_API_BASE=http://127.0.0.1:8000
```

### 开发阶段：连假后端（不需要真实模型、不需要等后端同学）

在**仓库根目录**执行：

```bash
python -m tests.fake_server --port 8000
```

它有 8 篇真实的中文制度文档，答案和引用都是真算出来的，还支持 7 种故障注入。

### 后期：连真实后端

同样改一行 `VITE_API_BASE`，页面代码一行不用动。

---

## 4. 目录结构

```
frontend/
├── index.html              # Vite 入口（只有 #app 和 main.js）
├── vite.config.js          # Vue 插件 + base:'./'
├── .env                    # VITE_API_BASE（后端地址）
├── src/
│   ├── main.js             # 挂载 Vue
│   ├── App.vue             # 对话状态 + 流式调度
│   ├── api/
│   │   └── protocol.ts     # ★ 唯一处理 SSE 协议的文件
│   ├── components/
│   │   ├── MessageList.vue    # 列表 + 空状态
│   │   ├── MessageBubble.vue  # 气泡 + Markdown + 错误态/重试
│   │   ├── SourcePanel.vue    # 引用来源面板
│   │   └── InputArea.vue      # 输入框 + 发送按钮
│   └── styles/global.css
└── package.json / package-lock.json
```

### 🔴 唯一的硬约定

**所有 SSE 协议处理只能在 `src/api/protocol.ts` 里。**
组件层只接收 `onDelta(text)` / `onCitation(refs)` 这类回调，不许出现
`"token"`、`"delta"`、`"refs"` 这些网络协议字面量。

这样契约一变，只改一个文件。

---

## 5. 用的契约

严格遵循 [docs/接口规范.md](../docs/接口规范.md) v1.0。

**请求**：`POST /api/chat`，body `{"question", "session_id"?}`

**七类事件**：

| 事件 | data |
|---|---|
| `start` | `{message_id, session_id, contract_version}` |
| `token` | `{delta}` |
| `tool_call` | `{tool, args, call_id}` |
| `tool_result` | `{tool, call_id, ok, hit_count, latency_ms, error?}` |
| `citation` | `{refs: [{ref_id, chunk_id, doc_name, chunk_index, score, source_path, start_line, text}]}` |
| `error` | `{code, message, fatal}` |
| `done` | `{finish_reason, usage?}` |

**引用字段是 snake_case**（`doc_name` / `text`），不是 `docName` / `snippet`。
改之前先看契约。

---

## 6. 异常场景自测

假后端认这些触发标记，粘到输入框里即可复现（完整说明见
[前端联调说明](../docs/前端联调说明-给成员一.md) 第 6 节）：

| 粘这个 | 应看到 |
|---|---|
| `__TRIGGER_TIMEOUT__ 年假有几天？` | 错误提示「模型响应超时」+ 重新提问按钮 |
| `__TRIGGER_LLM500__ 年假有几天？` | 错误提示「模型服务返回 500」 |
| `__TRIGGER_ABORT__ 年假有几天？` | 收到几个字后中断 → 提示「回答中断，请重试」 |
| `__TRIGGER_TOOLARGS__ 年假有几天？` | 仍给出兜底答案（不崩） |
| `__TRIGGER_UNKNOWNTOOL__ 年假有几天？` | 仍给出兜底答案（不崩） |
| `__TRIGGER_LOOP__ 年假有几天？` | 3 次检索后正常收尾 |
| `__TRIGGER_EMPTYKB__ 年假有几天？` | 「知识库中暂无相关信息」，且**没有引用卡片** |

**点「重新提问」必须能真的重发**（这是整合时修掉的 bug 之一）。

---

## 7. 整合记录（2026-10-29，成员六）

从原交付目录整合进来时，修掉了以下问题：

| # | 级别 | 问题 | 处理 |
|---|---|---|---|
| 1 | 🔴 崩溃 | `App.vue` 的 `handleRetry` 调用了未导入的 `ragStream`，点「重新提问」抛 `ReferenceError` | 抽成统一的 `runStream()`，主流程和重试共用一套逻辑 |
| 2 | 🔴 静默失败 | `SourcePanel.vue` 读 `src.docName` / `src.snippet`，但契约产出的是 `doc_name` / `text` → 引用面板全是空白，标题却显示「引用来源(3)」 | 改为读契约字段，并补上 `ref_id` 徽标、相关度、起始行号 |
| 3 | 🟡 误导 | `src/api/rag.js` 是死代码（无人 import），但内含错误路径 `/api/rag/ask` 和纯文本解析，且 mock 数据是假的「企业运营手册_v3.2.pdf」 | 未纳入主仓库，原文件留在 `RAG_test/` 备份目录 |
| 4 | 🟡 | 「正在检索知识库…」被拼进 `content`，会进 Markdown 渲染并被当成答案 | 改为独立的 `toolStatus` 状态字段，检索结束自动清除 |
| 5 | 🟡 | `.env` 用 `//` 注释，dotenv 只认 `#` | 改用 `#` |
| 6 | 🟡 | 残留 `console.log("=== handleSend执行…")` | 删除 |
| 7 | 🟡 | `.idea/` 被提交 | 未纳入，`.gitignore` 已覆盖 |
| 8 | 🟢 | `index.html` 残留 bolt.new 的 og:image 元信息 | 清理 |

### ⚠️ README 与交付不符之处

原交付 README 写「功能演示截图全部准备完毕」，但目录内**没有任何图片文件**。
截图是成员一交付清单里的明确要求，**验收前需要补**。

---

## 8. 已知限制

- 引用原文过长时列表只显示前 160 字，点「展开全文」看完整内容
- 多轮对话的上下文指代（「那二线城市呢」）不在本阶段范围
- Markdown 渲染在每个 token 到达时重算，超长答案略有开销（已用 `DOMPurify` 做 XSS 防护）
