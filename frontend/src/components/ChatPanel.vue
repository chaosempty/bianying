<script setup lang="ts">
import { nextTick, onMounted, ref } from 'vue'
import MarkdownIt from 'markdown-it'
import ReportReview from './ReportReview.vue'
import {
  api, streamChat, LoginRequired,
  type Chat, type Detail, type Report, type Source,
} from '../api/chat'

const emit = defineEmits<{ signedOut: [] }>()
const md = new MarkdownIt({ html: false, breaks: true }).disable('image')
const allowed = (url: string) => url.startsWith('https://openaccess.thecvf.com/')
md.validateLink = allowed
function sourceUrl(s: Source) {
  return allowed(s.url) ? s.url.split('#')[0] + '#page=' + s.page : undefined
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
const title = ref('')
const creating = ref(false)
const reports = ref<Report[]>([])
const reportId = ref('')
const condition = ref('')
const model = ref('')
const question = ref('')
const asking = ref('')
const draft = ref('')
const status = ref('')
const tools = ref('')
const transcript = ref<HTMLElement>()
const key = 'bianying.active'
const labels: Record<string, string> = {
  compare_d3: '图谱', search_d3: '文献', ok: '已找到', no_pair: '缺少对照',
  not_ready: '未入库', unavailable: '暂不可用', unverified: '未通过核对', empty: '未命中',
}

function clearSession() {
  logged.value = false
  chats.value = []
  detail.value = null
  reports.value = []
  register.value = creating.value = false
  user.value = password.value = title.value = reportId.value = question.value = ''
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
  if (id !== detail.value?.conversation_id) question.value = reportId.value = ''
  detail.value = next
  sessionStorage.setItem(key, id)
  tools.value = ''
  creating.value = false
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

async function refresh() {
  chats.value = await api<Chat[]>('/conversations')
  logged.value = true
  const id = sessionStorage.getItem(key)
  const current = chats.value.find(c => c.conversation_id === id) ?? chats.value[0]
  if (current) await openChat(current.conversation_id)
  else {
    detail.value = null
    creating.value = true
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

async function create() {
  const name = title.value.trim()
  if (!name) return
  const chat = await api<Chat>('/conversations', 'POST', { title: name })
  chats.value.unshift(chat)
  title.value = ''
  await openChat(chat.conversation_id)
}

function change(event: Event) {
  const select = event.target as HTMLSelectElement
  const id = select.value
  select.value = detail.value?.conversation_id ?? ''
  void work(() => openChat(id))
}

async function bind() {
  if (!detail.value || !reportId.value) return
  const id = detail.value.conversation_id
  await api('/conversations/' + id + '/reports/' + reportId.value, 'PUT')
  reportId.value = ''
  await openChat(id)
}

async function send() {
  const chat = detail.value
  const content = question.value.trim()
  if (!chat || !content) return
  asking.value = content
  status.value = '正在连接'
  draft.value = tools.value = ''
  scrollToEnd(true)
  try {
    await streamChat(chat.conversation_id, {
      content, research_condition: condition.value || null,
      ...(model.value ? { model: model.value } : {}),
    }, p => {
      if (p.type === 'status') {
        status.value = p.text
        if (p.tools) tools.value = Object.entries(p.tools)
          .map(([k, v]) => (labels[k] ?? k) + ' · ' + (labels[v] ?? v)).join('　')
      } else if (p.type === 'delta') {
        draft.value += p.text
      } else if (p.type === 'done') {
        chat.messages.push(
          { role: 'user', content, sources: [] },
          { role: 'assistant', content: draft.value, sources: p.sources },
        )
        question.value = ''
      }
      scrollToEnd()
    })
  } finally {
    status.value = asking.value = draft.value = ''
  }
}

onMounted(() => work(refresh))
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
    <span>媒体检测与报告问答</span>
    <button v-if="logged" class="plain" :disabled="busy" @click="work(logout)">退出登录</button>
  </header>
  <p v-if="starting" role="status">正在恢复会话…</p>
  <section v-else-if="!logged" class="welcome panel">
    <div class="intro">
      <small>辨影　/　媒体鉴别</small>
      <h2>从一份检测报告<br>开始提问</h2>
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

  <div v-else class="workspace">
    <slot :report-ready="reportReady" />
    <section class="panel chat">
      <ReportReview :reports="reports" @expired="clearSession" />
      <div class="row">
        <h2>报告问答</h2>
        <button class="plain" :disabled="busy" @click="work(refresh)">刷新记录</button>
        <button :disabled="busy" @click="creating = true">＋ 新建会话</button>
      </div>
      <p v-if="error" role="alert">{{ error }}</p>
      <fieldset :disabled="busy">
        <form v-if="creating" class="row" @submit.prevent="work(create)">
          <input v-model="title" aria-label="会话标题" placeholder="输入会话标题" maxlength="80" required>
          <button :disabled="!title.trim()">创建</button>
          <button v-if="detail" type="button" class="plain" @click="creating = false">取消</button>
        </form>
        <div v-if="!detail" class="empty">
          <h3>先新建一个会话</h3>
          <p>你可以直接提问，或绑定一份已完成的检测报告。</p>
        </div>
        <template v-else>
          <div class="row">
            <label for="history">当前会话</label>
            <select id="history" :value="detail.conversation_id" @change="change">
              <option v-for="c in chats" :key="c.conversation_id" :value="c.conversation_id">{{ c.title }}</option>
            </select>
          </div>
          <div class="row">
            <label for="report">检测报告</label>
            <select id="report" v-model="reportId">
              <option value="">{{ reports.length ? '选择一份报告' : '暂无已完成的报告' }}</option>
              <option v-for="r in reports" :key="r.report_id" :value="r.report_id">
                {{ r.model }} · {{ r.filename }} · {{ r.report_id.slice(-6) }}
              </option>
            </select>
            <button class="soft" :disabled="!reportId" @click="work(bind)">绑定</button>
          </div>
          <small v-if="detail.reports.length">已绑定　{{ detail.reports.map(r => r.model + ' · ' + r.filename).join('、') }}</small>

          <div ref="transcript" class="history" aria-label="对话内容" tabindex="0">
            <div v-if="!detail.messages.length && !asking" class="empty">
              <h3>想了解报告的哪一部分？</h3>
              <button class="soft" @click="question = '检测分数能直接换算成 AI 生成概率吗？'; condition = ''">如何理解检测分数？</button>
              <button class="soft" @click="question = 'D3 和 AIGVDet 在 GenVideo 基准上相差多少？'; condition = 'benchmark'">对照论文结果</button>
            </div>
            <article v-for="(m, i) in detail.messages" :key="i" :class="m.role">
              <strong>{{ m.role === 'user' ? '你' : '辨影' }}</strong>
              <p v-if="m.role === 'user'">{{ m.content }}</p>
              <div v-else class="markdown" v-html="md.render(m.content)"></div>
              <div v-if="m.sources.length" class="citations">
                <a v-for="(s, j) in m.sources" :key="j" :href="sourceUrl(s)"
                   target="_blank" rel="noopener noreferrer">
                  D3 论文 · 第 {{ s.page }} 页 ·
                  {{ s.kind === 'table' ? '已核对表 ' + s.table_no : '候选片段 ' + s.chunk_id }} ↗
                  <span v-if="s.kind === 'table' && s.chunk_ids?.length">
                    （原文片段 {{ s.chunk_ids.join('、') }}）
                  </span>
                </a>
              </div>
            </article>
            <article v-if="asking" class="user">{{ asking }}</article>
            <article v-if="draft" class="draft">{{ draft }}</article>
          </div>
          <div v-if="status || tools" role="status">{{ status }}　{{ tools }}</div>
          <form @submit.prevent="work(send)">
            <div class="row">
              <select v-model="condition" aria-label="问答模式">
                <option value="">普通聊天</option>
                <option value="benchmark">GenVideo 基准对照</option>
                <option value="jpeg_q60">JPEG q=60</option>
                <option value="jpeg_q100">JPEG q=100</option>
              </select>
              <select v-model="model" aria-label="对话模型">
                <option value="">默认模型</option>
                <option value="qwen">千问</option>
                <option value="deepseek">DeepSeek</option>
              </select>
            </div>
            <textarea v-model="question" rows="3" required maxlength="1000" aria-label="问题"
                      placeholder="输入问题，Ctrl + Enter 发送" @keydown.ctrl.enter.prevent="work(send)"></textarea>
            <div class="row">
              <small>{{ condition ? '对照 D3 与 AIGVDet，按阶段展示结果' : '按模型生成进度显示回答' }}</small>
              <button :disabled="!question.trim()">{{ asking ? '回答中…' : '发送问题 ↑' }}</button>
            </div>
          </form>
        </template>
      </fieldset>
    </section>
  </div>
</template>
