<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import MarkdownIt from 'markdown-it'
import VideoStatus from './VideoStatus.vue'
import MemoryPanel from './MemoryPanel.vue'
import ReportReview from './ReportReview.vue'
import {
  api, streamChat, LoginRequired,
  type Chat, type Detail, type Report, type Source, type MemoryReview, type AgentMetrics,
} from '../api/chat'

const emit = defineEmits<{ signedOut: [] }>()
const md = new MarkdownIt({ html: false, breaks: true }).disable('image')
const allowed = (url: string) => url.startsWith('https://openaccess.thecvf.com/')
md.validateLink = allowed
function sourceUrl(s: Source) {
  return allowed(s.url) ? s.url.split('#')[0] + '#page=' + s.page : undefined
}

function contextNote(agent: AgentMetrics) {
  const notes: string[] = []
  if (agent.rounds) notes.push(`工具调用 ${agent.rounds} 轮，共 ${agent.tool_count} 次`)
  const compressed = agent.budgets.find(b => b.before > b.input)
  if (compressed) notes.push(`首次裁剪的输入估算 ${compressed.before} → ${compressed.input} tokens`)
  else if (agent.budgets.some(b => b.summary)) notes.push('已参考早期问题摘要')
  return notes.join(' · ')
}

const user = ref('')
const password = ref('')
const register = ref(false)
const logged = ref(false)
const starting = ref(true)
const busy = ref(false)
const error = ref('')
const chats = ref<Chat[]>([])
const detail = ref<Detail | null>(null)
const reports = ref<Report[]>([])
const reportId = ref('')
const condition = ref('')
const model = ref('')
const question = ref('')
const asking = ref('')
const draft = ref('')
const status = ref('')
const memoryNotice = ref('')
const tools = ref('')
const transcript = ref<HTMLElement>()
const memoryPanel = ref<InstanceType<typeof MemoryPanel> | null>(null)
const memoryPrefix = /^请?记住\s*[：:]/
const key = 'bianying.active'
const labels: Record<string, string> = {
  compare_d3: '图谱', search_d3: '文献', ok: '已找到', no_pair: '缺少对照',
  not_ready: '未入库', unavailable: '暂不可用', unverified: '未通过核对', empty: '未命中',
}

function clearSession() {
  memoryNotice.value = ''
  logged.value = false
  chats.value = []
  detail.value = null
  reports.value = []
  register.value = false
  pendingCount.value = 0
  clearFile()
  user.value = password.value = reportId.value = question.value = ''
  condition.value = model.value = tools.value = ''
  sessionStorage.removeItem(key)
  emit('signedOut')
}

async function work(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await action()
  } catch (e) {
    if (e instanceof LoginRequired) {
      clearSession()
      if (starting.value) return
    }
    error.value = e instanceof Error ? e.message : '请检查网络'
  } finally {
    busy.value = starting.value = false
  }
}

function scrollToEnd(force = false) {
  const log = transcript.value
  if (!force && log && log.scrollHeight - log.scrollTop - log.clientHeight > 100) return
  void nextTick(() => {
    const el = transcript.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

async function openChat(id: string) {
  const next = await api<Detail>('/conversations/' + id)
  if (id !== detail.value?.conversation_id) {
    clearFile()
    question.value = reportId.value = condition.value = ''
  }
  memoryNotice.value = ''
  detail.value = next
  sessionStorage.setItem(key, id)
  tools.value = ''
  scrollToEnd(true)
}

async function fetchReports() {
  reports.value = await api<Report[]>('/reports?limit=100')
}

async function reportReady() {
  try {
    await fetchReports()
  } catch (e) {
    if (e instanceof LoginRequired) clearSession()
    error.value = '请刷新报告列表或重新登录'
  }
}

async function videoReady(cid: string) {
  const current = detail.value
  if (!current || current.conversation_id !== cid) return
  try {
    const next = await api<Detail>('/conversations/' + cid)
    if (detail.value !== current) return
    for (const item of next.reports) {
      if (!current.reports.some(r => r.report_id === item.report_id)) current.reports.push(item)
    }
    await reportReady()
  } catch (e) {
    if (e instanceof LoginRequired) clearSession()
    else if (detail.value === current) error.value = '请重新打开会话以同步视频报告'
  }
}

async function refresh() {
  chats.value = await api<Chat[]>('/conversations')
  logged.value = true
  const id = sessionStorage.getItem(key)
  const current = chats.value.find(c => c.conversation_id === id) ?? chats.value[0]
  if (current) await openChat(current.conversation_id)
  else {
    detail.value = null
  }
  await fetchReports()
}

async function login() {
  const body = { username: user.value.trim(), password: password.value }
  if (register.value) {
    await api('/auth/register', 'POST', body)
    register.value = false
  }
  await api('/auth/login', 'POST', body)
  password.value = ''
  await refresh()
}

async function logout() {
  await api('/auth/logout', 'POST')
  clearSession()
}

const toolsDialog = ref<HTMLDialogElement>()
const historyDialog = ref<HTMLDialogElement>()
const composer = ref<HTMLTextAreaElement>()
const picker = ref<HTMLInputElement>()
const attachment = ref<File>()
const videoRevision = ref(0)

type Insight = {
  message_id: number
  state: 'waiting' | 'running' | 'done' | 'partial' | 'expired' | 'cancelled'
  answer: string
  sources: Source[]
}
const insights = ref<Record<number, Insight>>({})
const insightLabels = {
  waiting: '等待视频结果', running: '正在解读', done: '检测解读',
  partial: '部分完成', expired: '等待已过期', cancelled: '已取消',
}

watch(() => [detail.value?.conversation_id, videoRevision.value] as const, ([cid], _, cleanup) => {
  insights.value = {}
  if (!cid) return
  let stopped = false
  let timer: number | undefined
  cleanup(() => {
    stopped = true
    window.clearTimeout(timer)
  })
  async function poll() {
    try {
      const rows = await api<Insight[]>('/conversations/' + cid + '/videos/insights')
      if (stopped) return
      insights.value = Object.fromEntries(rows.map(row => [row.message_id, row]))
      if (rows.some(r => r.state === 'waiting' || r.state === 'running')) {
        timer = window.setTimeout(poll, 3000)
      }
    } catch (e) {
      if (stopped) return
      if (e instanceof LoginRequired) return clearSession()
      timer = window.setTimeout(poll, 8000)
    }
  }
  void poll()
}, { immediate: true })

async function cancelInsight(mid: number) {
  const cid = detail.value?.conversation_id
  if (!cid || !window.confirm('只取消自动解读，视频仍继续检测。确认吗？')) return
  try {
    await api('/conversations/' + cid + '/videos/insights/' + mid + '/cancel',
              'POST', { confirmed: true })
  } finally {
    if (cid === detail.value?.conversation_id) videoRevision.value++
  }
}
const isVideo = (file?: File) => /\.mp4$/i.test(file?.name ?? '')
const previewUrl = ref('')
const dragging = ref(false)
const pendingCount = ref(0)
const previewing = computed(() => !attachment.value && !condition.value && memoryPrefix.test(question.value.trim()))
const empty = computed(() => !detail.value?.messages.length && !asking.value)
const enabled = computed(() => !busy.value && (!!question.value.trim() || !!attachment.value))
const modes: Record<string, string> = { benchmark: 'GenVideo 基准', jpeg_q60: 'JPEG Q60', jpeg_q100: 'JPEG Q100' }

function clearFile() {
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
  previewUrl.value = ''
  attachment.value = undefined
  if (picker.value) picker.value.value = ''
}
onUnmounted(clearFile)

function attach(files: FileList | null | undefined) {
  dragging.value = false
  if (busy.value || !files?.length) return
  const file = files[0]!
  const count = files.length
  clearFile()
  if (count > 1) error.value = '一次只能上传一个文件。'
  else if (!/\.(jpe?g|png|mp4)$/i.test(file.name)) error.value = '仅支持 JPG、PNG、MP4。'
  else if (file.size > (isVideo(file) ? 100 : 10) * 1024 * 1024)
    error.value = '图片上限 10 MiB，视频上限 100 MiB。'
  else {
    error.value = condition.value = ''
    attachment.value = file
    if (!isVideo(file)) previewUrl.value = URL.createObjectURL(file)
    composer.value?.focus()
  }
}

function paste(event: ClipboardEvent) {
  if (event.clipboardData?.files.length) {
    event.preventDefault()
    attach(event.clipboardData.files)
  }
}

function newChat() {
  historyDialog.value?.close()
  memoryNotice.value = ''
  clearFile()
  detail.value = null
  question.value = reportId.value = condition.value = error.value = ''
  sessionStorage.removeItem(key)
  void nextTick(() => composer.value?.focus())
}

async function ensureChat(name: string) {
  if (detail.value) return detail.value
  const title = Array.from(name.trim().replace(/\s+/g, ' ')).slice(0, 30).join('')
  const chat = await api<Chat>('/conversations', 'POST', { title: title || '新对话' })
  chats.value.unshift(chat)
  detail.value = { ...chat, reports: [], messages: [] }
  sessionStorage.setItem(key, chat.conversation_id)
  return detail.value
}

async function bind() {
  if (!reportId.value) return
  const chat = await ensureChat('报告问答')
  await api('/conversations/' + chat.conversation_id + '/reports/' + reportId.value, 'PUT')
  reportId.value = ''
  await openChat(chat.conversation_id)
  toolsDialog.value?.close()
}

function submitOnEnter(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  if (enabled.value) void work(send)
}

async function confirmForget(id: string, review: MemoryReview) {
  if (!review.token) {
    memoryNotice.value = review.text
    return
  }
  const accept = window.confirm(review.text)
  const result = await api<{ deleted: boolean }>(
    '/conversations/' + id + '/memory/decision', 'POST', { token: review.token, accept },
  )
  memoryNotice.value = result.deleted ? '已删除这条长期记忆，聊天记录保留。' : '已取消，记忆仍然保留。'
  if (result.deleted) await memoryPanel.value?.refresh()
}

async function send() {
  memoryNotice.value = ''
  const file = attachment.value
  const fallback = isVideo(file) ? '请用 D3 检测这个视频。' : '请检测这张图片并解释结果。'
  const content = question.value.trim() || (file ? fallback : '')
  if (!content) return
  if (previewing.value) {
    toolsDialog.value?.showModal()
    if (await memoryPanel.value?.preview(content.replace(memoryPrefix, '').trim(), model.value)) {
      question.value = ''
    }
    return
  }
  const title = !file && /^(请)?(帮我)?(忘掉|忘记|删除记忆)/.test(content) ? '记忆管理' : content
  const chat = await ensureChat(file && !question.value.trim() ? '媒体检测 · ' + file.name : title)
  const form = new FormData()
  form.set('content', content)
  if (model.value) form.set('model', model.value)
  if (file) form.set('file', file)
  const body = condition.value ? {
    content, research_condition: condition.value, model: model.value || undefined,
  } : form
  asking.value = content
  status.value = '正在连接'
  tools.value = draft.value = ''
  scrollToEnd(true)
  let detected = false
  let review: MemoryReview | undefined
  try {
    await streamChat(chat.conversation_id, body, p => {
      if (p.type === 'status') {
        status.value = p.text
        if (p.tools) tools.value = Object.entries(p.tools)
          .map(([k, v]) => (labels[k] ?? k) + ' · ' + (labels[v] ?? v)).join('　')
      } else if (p.type === 'delta') {
        draft.value += p.text
      } else if (p.type === 'done') {
        if (p.memory_review) {
          review = p.memory_review
          question.value = ''
          return
        }
        if (p.memory_pending) memoryPanel.value?.watchExtraction()
        chat.messages.push(
          { role: 'user', content, sources: [] },
          { role: 'assistant', message_id: p.message_id, content: draft.value,
            sources: p.sources, detections: p.detections, agent: p.agent },
        )
        for (const d of p.detections ?? []) {
          chat.reports.push({ report_id: d.report_id, model: d.model, filename: file?.name ?? '' })
          detected = true
        }
        question.value = condition.value = ''
        clearFile()
      }
      scrollToEnd()
    })
  } finally {
    if (isVideo(file) || content === '重试上个视频') videoRevision.value++
    status.value = asking.value = draft.value = ''
    scrollToEnd(true)
    void nextTick(() => composer.value?.focus())
  }
  if (review) await confirmForget(chat.conversation_id, review)
  if (detected) await reportReady()
}

onMounted(async () => {
  await work(refresh)
  scrollToEnd(true)
})
</script>


<template>
  <header class="topbar">
    <h1>
      <svg viewBox="0 0 40 40" width="38" aria-hidden="true">
        <rect width="40" height="40" rx="11" fill="#145748"/>
        <path d="M6 20 Q20 1 34 20 Q20 39 6 20Z" fill="none" stroke="#ceffd8" stroke-width="2.5"/>
        <circle cx="20" cy="20" r="5" fill="#ceffd8"/>
      </svg>
      辨影
    </h1>
    <span v-if="!logged">AI 媒体鉴别助手</span>
    <nav v-else>
      <button class="plain" :disabled="busy" @click="historyDialog?.showModal()">历史对话</button>
      <button class="plain" :disabled="busy" @click="newChat">新对话</button>
      <button class="soft" :disabled="busy" @click="toolsDialog?.showModal()">更多<span v-if="pendingCount" class="badge">{{ pendingCount }}</span></button>
    </nav>
  </header>
  <p v-if="starting" role="status">正在恢复会话…</p>
  <section v-else-if="!logged" class="welcome panel">
    <div class="intro">
      <small>辨影　/　媒体鉴别</small>
      <h2>上传一张图片<br>从对话开始鉴别</h2>
      <p>检测图片和视频，结合个人报告与论文原文，了解分数背后的依据。</p>
      <svg viewBox="0 0 400 200" aria-hidden="true">
        <g fill="none" stroke="currentColor" stroke-width="1.4">
          <ellipse v-for="n in 31" :key="n" cx="200" cy="100" :rx="173 - n * 3.9"
                   :ry="72 - n * .8" :transform="'rotate(' + (n - 12) * 2.1 + ' 200 100)'"/>
          <path d="M25 54V25H54 M346 25H375V54 M375 146V175H346 M54 175H25V146" stroke-width="3"/>
        </g>
        <circle cx="200" cy="100" r="21" fill="currentColor"/>
      </svg>
    </div>
    <form class="auth" @submit.prevent="work(login)">
      <h2>{{ register ? '创建账号' : '登录辨影' }}</h2>
      <label for="username">用户名</label>
      <input id="username" v-model="user" placeholder="3～32 位英文、数字或下划线"
             autocomplete="username" required pattern="[a-zA-Z0-9_]{3,32}">
      <label for="password">密码</label>
      <input id="password" v-model="password" type="password" minlength="10" maxlength="128"
             :autocomplete="register ? 'new-password' : 'current-password'" required placeholder="至少 10 位">
      <p v-if="error" role="alert">{{ error }}</p>
      <button type="submit" :disabled="busy">{{ register ? '注册并登录' : '登录' }}</button>
      <button class="plain" type="button" :disabled="busy" @click="register = !register; error = ''">
        {{ register ? '已有账号？返回登录' : '没有账号？注册' }}
      </button>
    </form>
  </section>

  <div v-else class="studio" :class="{ landing: empty }"
       @dragover.prevent="dragging = true" @dragleave.self="dragging = false"
       @drop.prevent="attach($event.dataTransfer?.files)">
    <div v-if="dragging" class="drop" @dragleave="dragging = false">松开以添加附件</div>
    <div v-if="empty" class="greeting">
      <svg class="waves" viewBox="0 0 240 100" fill="none" aria-hidden="true">
        <defs>
          <linearGradient id="wave" x1="0" x2="1">
            <stop stop-color="#a7cf7a"/><stop offset=".5" stop-color="#086048"/><stop offset="1" stop-color="#56b59c"/>
          </linearGradient>
        </defs>
        <g stroke="url(#wave)" stroke-width="1.25">
          <path v-for="i in 23" :key="i"
                :d="'M10 54 C 60 ' + (56-i*4) + ', 88 ' + (130-i*6) + ', 122 48 S 178 ' + (i*5-5) + ',230 48'"/>
        </g>
      </svg>
      <h2>想鉴别哪张图片或哪段视频？</h2>
      <p>上传图片或视频，或直接问我检测结果怎么看。</p>
    </div>
    <div v-else ref="transcript" class="history" aria-label="对话内容" tabindex="0">
      <article v-for="(m, i) in detail?.messages" :key="i" :class="m.role">
        <strong v-if="m.role === 'assistant'" class="byline">辨影</strong>
        <div v-if="m.detections?.length" class="signals">
          <div v-for="d in m.detections" :key="d.report_id">
            <span>{{ d.model }}</span><b>{{ d.synthetic_score.toFixed(4) }}</b>
          </div>
          <small>合成分数越高，合成信号越强。分数不等于生成概率。</small>
        </div>
        <p v-if="m.role === 'user'">{{ m.content }}</p>
        <div v-else class="markdown" v-html="md.render(m.content)"></div>
        <small v-if="m.agent && contextNote(m.agent)" class="contextNote">{{ contextNote(m.agent) }}</small>
        <section v-if="m.message_id && insights[m.message_id]" class="options insight" aria-live="polite">
          <div class="row">
            <strong>{{ insightLabels[insights[m.message_id]!.state] }}</strong>
            <button v-if="insights[m.message_id]!.state === 'waiting'" type="button" class="plain"
                    :disabled="busy" @click="work(() => cancelInsight(m.message_id!))">
              取消自动解读
            </button>
          </div>
          <div class="markdown" v-html="md.render(insights[m.message_id]!.answer)"></div>
          <div v-if="insights[m.message_id]!.sources.length" class="citations">
            <a v-for="(s, j) in insights[m.message_id]!.sources" :key="j"
               :href="sourceUrl(s)" target="_blank" rel="noopener noreferrer">
              D3 论文 · 第 {{ s.page }} 页 · {{ s.kind === 'table' ? '实验表格' : '方法片段' }}
            </a>
          </div>
        </section>
        <div v-if="m.sources.length" class="citations">
          <a v-for="(s, j) in m.sources" :key="j" :href="sourceUrl(s)"
             target="_blank" rel="noopener noreferrer">
            D3 论文 · 第 {{ s.page }} 页 ·
            {{ s.kind === 'table' ? '已核对表 ' + s.table_no : '候选片段 ' + s.chunk_id }} ↗
            <span v-if="s.kind === 'table' && s.chunk_ids?.length">（原文片段 {{ s.chunk_ids.join('、') }}）</span>
          </a>
        </div>
      </article>
      <article v-if="asking" class="user">{{ asking }}</article>
      <article v-if="asking" class="draft">
        <strong class="byline">辨影</strong>
        <span role="status" class="thinking">{{ status }} {{ tools }}</span>
        <p>{{ draft }}</p>
      </article>
    </div>
    <div class="composerArea">
      <VideoStatus v-if="detail" :cid="detail.conversation_id"
                   :revision="videoRevision" @expired="clearSession" @ready="videoReady" />
      <p v-if="memoryNotice" role="status">{{ memoryNotice }}</p>
      <p v-if="error" role="alert">{{ error }}</p>
      <form class="composer" @submit.prevent="work(send)">
        <div v-if="attachment" class="file">
          <img v-if="!isVideo(attachment)" :src="previewUrl" alt="待检测图片" @error="clearFile(); error = '图片无法预览，请重新选择。'">
          <span>{{ attachment.name }}</span>
          <button class="plain" type="button" :disabled="busy" aria-label="移除附件" @click="clearFile">×</button>
        </div>
        <textarea ref="composer" v-model="question" rows="2" maxlength="1000" aria-label="问题" :readonly="busy"
                  :placeholder="attachment ? '可以直接发送，或告诉我想用哪些模型检测…' : '输入问题，或将图片或视频拖到这里…'"
                  @paste="paste" @keydown="submitOnEnter"></textarea>
        <div class="actions">
          <input ref="picker" type="file" accept="image/jpeg,image/png,video/mp4,.mp4" hidden @change="attach(picker?.files)">
          <button class="attach" type="button" :disabled="busy" aria-label="上传附件" title="选择图片或视频" @click="picker?.click()">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
              <path d="m20 11-8.9 8.9a6 6 0 0 1-8.5-8.5l9.1-9.1a4 4 0 0 1 5.7 5.7L8.3 17a2 2 0 1 1-2.8-2.8l8.6-8.6"/>
            </svg>
          </button>
          <small v-if="!condition">{{ attachment ? '附件在本机检测' : '图片 ≤ 10 MiB · MP4 ≤ 100 MiB' }}</small>
          <button v-else type="button" class="soft" :disabled="busy" @click="condition = ''">{{ modes[condition] }} ×</button>
          <button type="submit" class="send" :disabled="!enabled"
                  :aria-label="previewing ? '预览记忆' : '发送问题'" :title="previewing ? '预览记忆' : '发送 · Enter'">
            <span v-if="previewing">预览记忆</span>
            <svg v-else width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M12 20V4M5 11l7-7 7 7"/>
            </svg>
          </button>
        </div>
      </form>
      <small class="footnote">{{ empty ? '试着说「用两个模型交叉验证，解释各自的分数」' : 'Enter 发送 · Shift + Enter 换行' }}</small>
    </div>

    <dialog ref="historyDialog" aria-label="历史对话" @click.self="historyDialog?.close()">
      <div class="dialogBody">
        <div class="row"><h2>历史对话</h2><button class="plain" type="button" @click="historyDialog?.close()">关闭</button></div>
        <p v-if="!chats.length">发送第一条消息后，对话会出现在这里。</p>
        <button v-for="chat in chats" :key="chat.conversation_id" type="button" class="chatLink"
                :class="chat.conversation_id === detail?.conversation_id ? 'soft' : 'plain'"
                @click="historyDialog?.close(); work(() => openChat(chat.conversation_id))">{{ chat.title }}</button>
      </div>
    </dialog>
    <dialog ref="toolsDialog" class="more" aria-label="更多功能" @click.self="toolsDialog?.close()">
      <div class="dialogBody">
        <div class="row"><h2>更多功能</h2><button class="plain" type="button" @click="toolsDialog?.close()">返回对话</button></div>
        <p v-if="error" role="alert">{{ error }}</p>
        <MemoryPanel ref="memoryPanel" @pending="pendingCount = $event" @expired="clearSession" />
        <details class="options">
          <summary>手动检测 · 图片与视频</summary>
          <slot :report-ready="reportReady" />
        </details>
        <ReportReview :reports="reports" @expired="clearSession" />
        <details class="options">
          <summary>关联已有报告</summary>
          <div class="row">
            <select v-model="reportId" aria-label="检测报告">
              <option value="">{{ reports.length ? '选择一份报告' : '暂无已完成的报告' }}</option>
              <option v-for="r in reports" :key="r.report_id" :value="r.report_id">
                {{ r.model }} · {{ r.filename }} · {{ r.report_id.slice(-6) }}
              </option>
            </select>
            <button :disabled="busy || !reportId" @click="work(bind)">关联到对话</button>
          </div>
          <small v-if="detail?.reports.length">已关联 {{ detail.reports.map(r => r.model).join('、') }}</small>
        </details>
        <div class="row">
          <label for="model-setting">对话模型</label>
          <select id="model-setting" v-model="model">
            <option value="">自动选择已配置模型</option>
            <option value="qwen">千问</option>
            <option value="deepseek">DeepSeek</option>
          </select>
        </div>
        <div class="row">
          <label for="research">下次提问</label>
          <select id="research" v-model="condition" :disabled="!!attachment">
            <option value="">自动问答</option>
            <option v-for="(label, id) in modes" :key="id" :value="id">{{ label }}</option>
          </select>
        </div>
        <div class="row">
          <button type="button" class="plain" :disabled="busy" @click="work(refresh)">刷新记录</button>
          <button type="button" class="plain" :disabled="busy" @click="work(logout)">退出登录</button>
        </div>
      </div>
    </dialog>
  </div>
</template>

<style scoped>
.topbar nav { display: flex; gap: 4px; margin-left: auto }
.topbar nav button { padding: 8px 13px }
.topbar nav .badge { display: inline-block; margin-left: 6px; padding: 0 5px; font-size: 12px; color: white; background: #145748; border: 0; border-radius: 10px }
.studio { width: min(100%, 804px); margin: auto; height: calc(100dvh - 126px); min-height: 430px; display: flex; flex-direction: column }
.landing { justify-content: center; padding-bottom: min(11vh, 100px) }
.greeting { text-align: center; margin-bottom: 34px }
.waves { width: 200px; height: auto; margin-bottom: 8px }
.greeting h2 { font-size: clamp(26px, 4vw, 36px); letter-spacing: .02em; margin-bottom: 10px }
.greeting p { color: #56726a }
.composer { background: white; border: 1px solid #cfdfd8; padding: 19px 17px 13px; border-radius: 22px; gap: 10px; box-shadow: 0 12px 35px #103c300a, 0 3px 6px #103c3006 }
.composer:focus-within { border-color: #7aa898; box-shadow: 0 8px 35px #13433112 }
.composer textarea { padding: 0 4px; border: none; outline: none; resize: none; font-size: 16px; width: 100%; min-height: 64px; line-height: 1.6 }
.actions, .file { display: flex; align-items: center; gap: 11px }
.actions button { display: inline-flex; justify-content: center; align-items: center; padding: 9px; border-radius: 24px }
.actions .send { margin-left: auto }
.actions .attach { color: #315e50; background: #f1f6f3 }
.actions .send:disabled { opacity: .55 }
.footnote { display: block; text-align: center; font-size: 12px; margin-top: 13px; color: #648177 }
.composerArea [role=alert] { margin-bottom: 8px }
.file { width: fit-content; max-width: 100%; background: #eff6f3; padding: 5px 7px; border-radius: 10px }
.file span { overflow: hidden; white-space: nowrap; text-overflow: ellipsis }
.file button { padding: 0 5px; font-size: 21px }
.file img { width: 54px; height: 54px; border-radius: 7px; object-fit: cover }
.drop { position: fixed; inset: 12px; background: #edfcf4f5; color: #135845; border: 2px dashed #74a68c; border-radius: 20px; display: grid; place-items: center; font-size: 22px; z-index: 10 }
.history { flex: 1; min-height: 150px; max-height: none; border: none; padding: 12px 8px 24px 0; overflow-wrap: anywhere; scrollbar-width: thin }
.history article { line-height: 1.8; font-size: 16px; margin-bottom: 20px }
.history .user { width: fit-content; max-width: 86%; margin-left: auto; background: #dfeee7; padding: 10px 18px }
.history .assistant, .history .draft { padding: 0 4px }
.byline { display: inline-flex; align-items: center; gap: 8px; font-size: 14px; margin: 0 0 8px }
.byline::before { content: ''; width: 9px; height: 9px; background: #1d755e; border-radius: 50%; box-shadow: 0 0 0 3px #d6ebe3 }
.thinking { margin-left: 12px }
.contextNote { display: block; margin-top: 8px; color: #537069; font-size: 12px; font-variant-numeric: tabular-nums }
.signals { display: flex; gap: 8px; flex-wrap: wrap; margin: 5px 0 14px }
.signals div { background: white; border: 1px solid #dbe7e1; border-radius: 12px; padding: 10px 16px; flex: 1 1 185px }
.signals span { font-size: 13px; color: #4c7166 }
.signals b { display: block; font-variant-numeric: tabular-nums; font-size: 22px }
.signals small { flex-basis: 100% }
dialog { color: inherit; border: 1px solid #dbe7e1; border-radius: 18px; max-height: 85dvh; width: min(440px, 94vw); padding: 0; margin: auto; box-shadow: 0 24px 75px #072e2421 }
dialog.more { width: min(680px, 94vw) }
dialog::backdrop { background: #17312a52; backdrop-filter: blur(3px) }
.dialogBody { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; padding: 20px }
.dialogBody .row { justify-content: space-between }
.chatLink { text-align: left; overflow-wrap: anywhere }
.options { padding: 10px 16px; border: 1px solid #dbe8e0; border-radius: 12px; background: #f3f8f5 }
.options summary { font-weight: 600; cursor: pointer }
.insight { margin-top: 12px; font-variant-numeric: tabular-nums }
.insight .row { justify-content: space-between }
.insight button { padding: 4px 8px; font-size: 14px }
.options[open] summary { margin-bottom: 12px }
@media (max-width: 800px) {
  .studio { height: calc(100dvh - 96px) }
  .greeting { margin-bottom: 26px }
  .topbar nav button { padding: 7px }
  .dialogBody { padding: 14px }
  .actions small { font-size: 12px }
  .actions { gap: 6px }
  .composer { padding: 14px }
  .waves { width: 150px }
}
</style>
