<script setup lang="ts">
import { ref, watch } from 'vue'
import { api, LoginRequired, type Report } from '../api/chat'

type Row = {
  model: string | null
  profile: string | null
  score: number | null
  direction: 'higher_more_synthetic' | 'lower_more_synthetic' | null
  reference: number | null
  signal: 'synthetic_side' | 'real_side' | 'unknown'
  reason: string
  sampling?: {
    sampled_frames: number | null
    first_sample_seconds: number | null
    last_sample_seconds: number | null
    rgb_score: number | null
    optical_flow_score: number | null
  }
}
type Review = {
  relation: 'agree' | 'disagree' | 'insufficient'
  reason: string
  rows: Row[]
  verdict: 'uncertain'
  notice: string
}

const props = defineProps<{ reports: Report[] }>()
const emit = defineEmits<{ expired: [] }>()
const first = ref('')
const second = ref('')
const result = ref<Review | null>(null)
const error = ref('')
const busy = ref(false)
const labels = { agree: '参考信号一致', disagree: '参考信号分歧', insufficient: '对照依据不足' }
const signals = { synthetic_side: '偏合成侧', real_side: '偏真实侧', unknown: '未归类' }
const directions = {
  higher_more_synthetic: '越高越偏合成',
  lower_more_synthetic: '越低越偏合成',
}

watch(first, id => {
  if (!id || id === second.value) second.value = ''
})

watch([first, second], () => {
  result.value = null
  error.value = ''
})
watch(() => props.reports, rows => {
  if (!rows.some(r => r.report_id === first.value)) first.value = ''
  if (!rows.some(r => r.report_id === second.value)) second.value = ''
})

async function compare() {
  if (!first.value || first.value === second.value || busy.value) return
  const ids = [first.value, second.value].filter(Boolean)
  result.value = null
  error.value = ''
  busy.value = true
  try {
    const data = await api<Review>('/reports/compare', 'POST', { report_ids: ids })
    if (ids[0] === first.value && (ids[1] ?? '') === second.value) result.value = data
  } catch (e) {
    if (e instanceof LoginRequired) emit('expired')
    error.value = e instanceof Error ? e.message : '报告读取失败'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <details class="review">
    <summary>
      <span>检测报告对照</span>
      <small>{{ reports.length ? '单份解读 / 双模型对照' : '暂无报告' }}</small>
    </summary>
    <p v-if="!reports.length">暂无报告。先完成一次图片或视频检测。</p>
    <form v-else @submit.prevent="compare">
      <small>选择一份报告，或对照同一文件的两种检测结果。只读取已有报告，不会绑定会话。</small>
      <div class="columns">
        <label>主报告
          <select v-model="first" aria-label="主报告" :disabled="busy" required>
            <option value="">请选择第一份报告</option>
            <option v-for="r in reports" :key="r.report_id" :value="r.report_id">
              {{ r.model }} · {{ r.filename }} · {{ r.report_id.slice(-6) }}
            </option>
          </select>
        </label>
        <label>对照报告（可选）
          <select v-model="second" aria-label="对照报告" :disabled="busy || !first">
            <option value="">只看第一份报告</option>
            <option v-for="r in reports" :key="r.report_id" :value="r.report_id"
                    :disabled="r.report_id === first">
              {{ r.model }} · {{ r.filename }} · {{ r.report_id.slice(-6) }}
            </option>
          </select>
        </label>
      </div>
      <button :disabled="busy || !first || first === second">
        {{ busy ? '读取中…' : '查看报告依据' }}
      </button>
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
    <section v-if="result" aria-live="polite">
      <div class="summary" :class="result.relation">
        <h3>{{ result.rows.length === 1 ? '单份报告解读' : labels[result.relation] }}</h3>
        <p>{{ result.reason }}</p>
      </div>
      <div class="columns">
        <article v-for="(row, i) in result.rows" :key="i">
          <small>{{ i === 0 ? '主报告' : '对照报告' }} · {{ row.model ?? '未知模型' }}</small>
          <h4>{{ signals[row.signal] }}</h4>
          <p>原始分数 <b>{{ row.score ?? '缺失或无效' }}</b></p>
          <p>{{ row.direction ? directions[row.direction] : '方向未知' }}</p>
          <p>参考分界 {{ row.reference ?? '无' }}</p>
          <p v-if="row.sampling">
            采样 {{ row.sampling.sampled_frames ?? '?' }} 帧 ·
            {{ row.sampling.first_sample_seconds ?? '?' }} 至
            {{ row.sampling.last_sample_seconds ?? '?' }} 秒
          </p>
          <p v-if="row.sampling?.rgb_score != null">
            RGB {{ row.sampling.rgb_score }} · 光流 {{ row.sampling.optical_flow_score ?? '?' }}
          </p>
          <p class="reason">{{ row.reason }}</p>
          <small>{{ row.profile ?? '未记录推理配置' }}</small>
        </article>
      </div>
      <p class="notice"><strong>真伪未定。</strong>{{ result.notice }}</p>
    </section>
  </details>
</template>

<style scoped>
.review { min-width: 0; padding: 12px 16px; background: #f3f8f5; border: 1px solid #dbe8e0; border-radius: 12px }
summary { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; cursor: pointer; font-weight: 600 }
summary::-webkit-details-marker { display: none }
summary small { margin-left: auto; font-weight: 400 }
summary::after { content: ''; width: 7px; height: 7px; margin: 0 3px 4px 4px; border: solid #396859; border-width: 0 2px 2px 0; transform: rotate(45deg) }
details[open] summary::after { transform: rotate(225deg); margin-top: 7px }
form, section, .notice, .review > p { margin-top: 12px }
.columns { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 225px), 1fr)); gap: 10px }
select { display: block; width: 100%; margin-top: 5px; font-weight: 400 }
.summary { padding-left: 12px; border-left: 3px solid #80958d; margin-bottom: 12px }
.summary.agree { border-color: #287758 }
.summary.disagree { border-color: #c16b23 }
article { min-width: 0; background: white; padding: 14px; border-radius: 10px; overflow-wrap: anywhere; font-size: 14px }
h4 { margin: 3px 0 8px; font-size: 17px }
b { font-variant-numeric: tabular-nums }
.reason { margin: 10px 0 5px; border-top: 1px solid #e7eee9; padding-top: 8px }
.notice { font-size: 14px; color: #49665e }
</style>
