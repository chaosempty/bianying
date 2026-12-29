<script setup lang="ts">
import { ref, watch } from 'vue'
import { api, LoginRequired } from '../api/chat'

type Task = {
  model: string
  status: 'queued' | 'running' | 'failed' | 'succeeded'
  attempts: number
  limit: number
  signal?: { score: number | null; direction: string; reason: string }
}

const props = defineProps<{ cid: string; revision: number }>()
const emit = defineEmits<{ ready: [cid: string]; expired: [] }>()
const tasks = ref<Task[]>([])
const error = ref('')
const labels = {
  queued: '等待 Worker 领取', running: '正在检测',
  failed: '检测失败', succeeded: '已完成',
}

watch(() => [props.cid, props.revision] as const, ([cid], _, cleanup) => {
  tasks.value = []
  error.value = ''
  let stopped = false
  let timer: number | undefined
  cleanup(() => {
    stopped = true
    window.clearTimeout(timer)
  })
  let received = 0
  async function poll() {
    try {
      const rows = await api<Task[]>('/conversations/' + cid + '/videos/latest')
      if (stopped) return
      error.value = ''
      tasks.value = rows
      const complete = rows.filter(t => t.status === 'succeeded').length
      if (complete > received) emit('ready', cid)
      received = complete
      if (!rows.some(t => t.status === 'queued' || t.status === 'running')) return
      timer = window.setTimeout(poll, 3000)
    } catch (e) {
      if (stopped) return
      if (e instanceof LoginRequired) return emit('expired')
      error.value = '视频状态暂时不可用，稍后自动重试。'
      timer = window.setTimeout(poll, 8000)
    }
  }
  void poll()
}, { immediate: true })
</script>

<template>
  <aside v-if="tasks.length || error" aria-live="polite">
    <header>
      <strong>最近的视频任务</strong>
      <small v-if="tasks.some(t => t.status === 'queued' || t.status === 'running')">
        自动更新中
      </small>
    </header>
    <p v-if="error">{{ error }}</p>
    <section v-for="t in tasks" :key="t.model">
      <b>{{ t.model === 'd3' ? 'D3' : 'AIGVDet' }}</b>
      <span :class="t.status">{{ labels[t.status] }}</span>
      <span v-if="t.signal">
        原始分数 {{ t.signal.score?.toFixed(4) ?? '缺失' }} · {{ t.signal.reason }}
      </span>
      <span v-if="t.status === 'failed'">
        {{ t.attempts < t.limit ? '可发送「重试上个视频」' : '尝试次数已达上限' }}
      </span>
    </section>
  </aside>
</template>

<style scoped>
aside { background: #f3f8f6; color: #184c40; border: 1px solid #d6e7de; border-radius: 14px;
        padding: 12px 16px; margin-bottom: 10px; font-size: 14px; max-height: 24vh; overflow: auto }
header, section { display: flex; align-items: center; gap: 6px 12px; flex-wrap: wrap }
header { justify-content: space-between }
small { color: #55756b }
section { margin-top: 8px; font-size: 13px; font-variant-numeric: tabular-nums }
b { min-width: 64px }
.running, .queued, .succeeded, .failed { padding: 3px 8px; border-radius: 12px }
.running, .queued { background: #f7ecd1; color: #775315 }
.succeeded { background: #d8f1e5 }
.failed { background: #fbe5df; color: #943d29 }
</style>
