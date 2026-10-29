// src/api/protocol.ts
export interface Citation {
  ref_id: number;
  chunk_id: string;
  doc_name: string;
  chunk_index: number;
  score: number;
  source_path: string;
  start_line: number;
  text?: string;
}

export type StreamEvent =
  | { type: 'start'; message_id: string; session_id: string }
  | { type: 'token'; delta: string }
  | { type: 'tool_call'; tool: string; args: Record<string, unknown>; call_id: string }
  | { type: 'tool_result'; ok: boolean; hit_count?: number; latency_ms?: number }
  | { type: 'citation'; refs: Citation[] }
  | { type: 'error'; code: string; message: string; fatal: boolean }
  | { type: 'done'; finish_reason: string };

export interface StreamHandlers {
  onStart?: (e: Extract<StreamEvent, { type: 'start' }>) => void;
  onDelta?: (delta: string) => void;
  onToolCall?: (e: Extract<StreamEvent, { type: 'tool_call' }>) => void;
  onToolResult?: (e: Extract<StreamEvent, { type: 'tool_result' }>) => void;
  onCitation?: (refs: Citation[]) => void;
  onError?: (code: string, message: string) => void;
  onDone?: (finishReason: string) => void;
}

const BASE = import.meta.env.VITE_API_BASE ?? 'http://127.0.0.1:8000';

/** 把一帧文本（不含空行）解析成事件对象；无法解析返回 null。 */
function parseFrame(frame: string): StreamEvent | null {
  let name = '';
  const dataLines: string[] = [];
  for (const raw of frame.split('\n')) {
    const line = raw.replace(/\r$/, '');
    if (!line || line.startsWith(':')) continue;
    if (line.startsWith('event:')) name = line.slice(6).trim();
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''));
  }
  if (!name || dataLines.length === 0) return null;

  let data: any;
  try {
    data = JSON.parse(dataLines.join('\n'));
  } catch {
    return null; // 单帧解析失败不中断整条流
  }

  switch (name) {
    case 'start':       return { type: 'start', ...data };
    case 'token':       return { type: 'token', ...data };
    case 'tool_call':   return { type: 'tool_call', ...data };
    case 'tool_result': return { type: 'tool_result', ...data };
    case 'citation':    return { type: 'citation', ...data };
    case 'error':       return { type: 'error', ...data };
    case 'done':        return { type: 'done', ...data };
    default:            return null; // 未知事件忽略，保证向后兼容
  }
}

/**
 * 发起一次流式问答。返回一个 abort 函数。
 */
export function streamChat(
  question: string,
  handlers: StreamHandlers,
  opts: { sessionId?: string; signal?: AbortSignal } = {},
): () => void {
  const controller = new AbortController();
  const signal = opts.signal ?? controller.signal;

  (async () => {
    let sawDone = false;
    let sawFatal = false;

    try {
      const resp = await fetch(`${BASE}/api/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json; charset=utf-8', Accept: 'text/event-stream' },
        body: JSON.stringify({ question, session_id: opts.sessionId }),
        signal,
      });

      // —— 错误路径 A：非 2xx，响应体是 JSON ——
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        // 容错：契约是 {error:{code,message}}，也兼容平铺的 {code,message}
        handlers.onError?.(
          body?.error?.code ?? body?.code ?? `HTTP_${resp.status}`,
          body?.error?.message ?? body?.message ?? '请求失败',
        );
        return;
      }
      if (!resp.body) {
        handlers.onError?.('NO_BODY', '服务未返回流式响应');
        return;
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        let idx = buffer.indexOf('\n\n');
        while (idx !== -1) {
          const frame = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);
          const ev = parseFrame(frame);

          if (ev) {
            switch (ev.type) {
              case 'start':       handlers.onStart?.(ev); break;
              case 'token':       handlers.onDelta?.(ev.delta); break;
              case 'tool_call':   handlers.onToolCall?.(ev); break;
              case 'tool_result': handlers.onToolResult?.(ev); break;
              case 'citation':    handlers.onCitation?.(ev.refs); break;
              case 'error':
                sawFatal = sawFatal || ev.fatal;
                handlers.onError?.(ev.code, ev.message); // —— 错误路径 B ——
                break;
              case 'done':
                sawDone = true;
                handlers.onDone?.(ev.finish_reason);
                break;
            }
          }
          idx = buffer.indexOf('\n\n');
        }
      }

      // —— 兜底：流结束了，但既没 done 也没有致命错误 ——
      if (!sawDone && !sawFatal) {
        handlers.onError?.('STREAM_INCOMPLETE', '回答中断，请重试');
      }
    } catch (err: any) {
      if (err?.name === 'AbortError') return; // 用户主动停止，不算错误
      handlers.onError?.('NETWORK_ERROR', err?.message ?? '网络异常');
    }
  })();

  return () => controller.abort();
}