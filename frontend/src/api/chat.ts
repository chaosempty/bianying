export type Source = {
  kind: 'table' | 'passage'
  url: string
  page: number
  table_no?: number
  chunk_id?: string
  chunk_ids?: string[]
}
export type Detection = { report_id: string; model: string; synthetic_score: number }
export type AgentMetrics = {
  rounds: number
  tool_count: number
  budgets: { before: number; input: number; limit: number; history: number; summary: number }[]
}
export type Msg = {
  message_id?: number
  role: 'user' | 'assistant'; content: string; sources: Source[]; detections?: Detection[]; agent?: AgentMetrics
}
export type Chat = { conversation_id: string; title: string }
export type Report = { report_id: string; filename: string; model: string }
export type Detail = Chat & { messages: Msg[]; reports: Report[] }
export type MemoryReview = { text: string; token?: string }
type Packet =
  | { type: 'status'; text: string; tools?: Record<string, string> }
  | { type: 'delta' | 'error'; text: string }
  | { type: 'done'; message_id?: number; sources: Source[]; memory_pending?: boolean
      detections?: Detection[]; memory_review?: MemoryReview; agent?: AgentMetrics }

export class LoginRequired extends Error {}

async function request(path: string, method: string, body?: object) {
  const res = await fetch(path, {
    method, credentials: 'same-origin',
    headers: {
      ...(body && !(body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}),
      ...(path.endsWith('/chat/assistant') || path.endsWith('/chat/stream')
        ? { 'Idempotency-Key': crypto.randomUUID() } : {}),
    },
    body: body instanceof FormData ? body : body ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) {
    const info = await res.json().catch(() => null)
    const msg = typeof info?.detail === 'string' ? info.detail
      : res.status === 422 ? '请检查输入内容和长度' : '请求失败 ' + res.status
    if (res.status === 401) throw new LoginRequired(msg)
    throw new Error(msg)
  }
  return res
}

export async function api<T>(path: string, method = 'GET', body?: object): Promise<T> {
  return (await request(path, method, body)).json()
}

export async function streamChat(id: string, body: object, receive: (p: Packet) => void) {
  const route = body instanceof FormData ? 'assistant' : 'stream'
  const res = await request('/conversations/' + id + '/chat/' + route, 'POST', body)
  if (!res.body || !res.headers.get('content-type')?.includes('text/event-stream')) {
    throw new Error('没有收到事件流，请检查 Vite 代理')
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) throw new Error('连接提前结束，请刷新核对历史')
      buffer = (buffer + value).replace(/\r\n/g, '\n')
      let end = buffer.indexOf('\n\n')
      while (end !== -1) {
        const block = buffer.slice(0, end)
        buffer = buffer.slice(end + 2)
        if (block.startsWith('data:')) {
          const p: Packet = JSON.parse(block.slice(5))
          if (p.type === 'error') throw new Error(p.text)
          receive(p)
          if (p.type === 'done') return
        }
        end = buffer.indexOf('\n\n')
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}
