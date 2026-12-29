<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { api, LoginRequired } from '../api/chat'

const emit = defineEmits<{ expired: []; pending: [count: number] }>()
const labels = { experience: '经验背景', goal: '学习目标', interest: '兴趣方向', skill: '技能', project: '参与项目' }
type Key = keyof typeof labels
type Candidate = { field: Key; value: string }
type Item = Candidate & { memory_id: number; version: number }
type Suggestion = Candidate & { id: number; action: 'ADD' | 'UPDATE'; target_id: number | null }
type Mode = 'off' | 'review' | 'auto'
type Snapshot = { mode: Mode; items: Item[]; suggestions: Suggestion[]; processing: boolean }

const base = '/me/memories'
const panel = ref<HTMLDetailsElement>()
const input = ref<HTMLInputElement>()
const items = ref<Item[]>([])
const editing = ref<Item>()
const mode = ref<Mode>('off')
const suggestions = ref<Suggestion[]>([])
const processing = ref(false)
const pending = ref(false)
const count = computed(() => suggestions.value.length + Number(pending.value))
watch(count, value => emit('pending', value))
let timer: number | undefined
let disposed = false
const field = ref<Key>('goal')
const value = ref('')
const busy = ref(false)
const notice = ref('')
const error = ref('')
function isSingle(key: Key) {
  return key === 'experience' || key === 'goal'
}

const current = computed(() => {
  if (editing.value) return editing.value
  if (isSingle(field.value)) return items.value.find(item => item.field === field.value)
  return undefined
})
const groups = computed(() => Object.entries(labels).map(([key, label]) => ({
  key: key as Key, label, rows: items.value.filter(item => item.field === key),
})))

async function work(task: () => Promise<void>) {
  if (busy.value) return false
  busy.value = true
  error.value = notice.value = ''
  try {
    await task()
    return true
  } catch (e) {
    if (e instanceof LoginRequired) emit('expired')
    else error.value = e instanceof Error ? e.message : '请求失败，请稍后重试'
    return false
  } finally {
    busy.value = false
  }
}

function watchExtraction(delay = 600) {
  if (disposed) return
  processing.value = true
  window.clearTimeout(timer)
  timer = window.setTimeout(() => {
    if (busy.value) watchExtraction(1000)
    else void refresh()
  }, delay)
}

function applyState(state: Snapshot) {
  const added = state.mode === 'auto' && processing.value &&
    state.items.length > items.value.length
  items.value = state.items
  mode.value = state.mode
  suggestions.value = state.suggestions
  processing.value = state.processing
  if (added) notice.value = '已自动保存新记忆，可在下方编辑或删除。'
  if (state.processing) watchExtraction(1800)
}

async function refresh() {
  const ok = await work(async () => applyState(await api<Snapshot>(base + '/proactive')))
  if (!ok) processing.value = false
}

onMounted(refresh)
onUnmounted(() => {
  disposed = true
  window.clearTimeout(timer)
})

function changeMode(event: Event) {
  const select = event.target as HTMLSelectElement
  const next = select.value
  select.value = mode.value
  if (suggestions.value.length && !window.confirm('切换模式会清空待确认建议，已保存的记忆会保留。继续吗？')) return
  void work(async () => {
    applyState(await api<Snapshot>(base + '/proactive', 'PUT', { mode: next }))
    notice.value = next === 'off' ? '已关闭主动提取，已保存的记忆仍然有效。' : '设置已保存，从下次普通聊天开始生效。'
  })
}

async function decide(item: Suggestion, accept: boolean) {
  applyState(await api<Snapshot>(base + '/suggestions/' + item.id, 'POST', { accept }))
  notice.value = accept ? '已保存，将在下一次普通问答中生效。' : '已忽略这条建议。'
}

function resetDraft() {
  value.value = notice.value = error.value = ''
  pending.value = false
  editing.value = undefined
}

function edit(key: Key, item?: Item) {
  if (value.value.trim() && !window.confirm('替换尚未保存的记忆草稿吗？')) return
  resetDraft()
  field.value = key
  editing.value = item
  value.value = item?.value ?? ''
  input.value?.focus()
}

async function preview(text: string, model: string) {
  if (panel.value) {
    panel.value.open = true
    panel.value.scrollIntoView({ block: 'nearest' })
  }
  if (busy.value) return false
  if (!text || text.length > 300) {
    error.value = '请在“记住”后填写 1～300 个字'
    return false
  }
  if (value.value.trim() && !window.confirm('替换尚未保存的记忆草稿吗？')) return false
  const ok = await work(async () => {
    notice.value = '正在提取候选内容…'
    const result = await api<{ candidate: Candidate | null }>(
      base + '/preview', 'POST', { text, model: model || undefined },
    )
    resetDraft()
    if (!result.candidate) {
      notice.value = '未提取到适合长期保存的内容，可以手动填写。'
      return
    }
    field.value = result.candidate.field
    value.value = result.candidate.value
    pending.value = true
  })
  if (ok && pending.value) {
    await nextTick()
    input.value?.focus()
    return true
  }
  return false
}

defineExpose({ preview, watchExtraction, refresh })

async function save() {
  const row = current.value
  const data = { value: value.value.trim(), confirmed: true }
  const state = row
    ? await api<Snapshot>(base + '/items/' + row.memory_id, 'PUT', { ...data, version: row.version })
    : await api<Snapshot>(base + '/items', 'POST', { ...data, field: field.value })
  applyState(state)
  resetDraft()
  notice.value = '已保存，将在下一次普通问答中生效。'
}

async function forget(item: Item) {
  if (!window.confirm('删除「' + item.value + '」吗？已有聊天记录仍会保留。')) return
  applyState(await api<Snapshot>(base + '/items/' + item.memory_id, 'DELETE', {
    confirmed: true, version: item.version,
  }))
  if (editing.value?.memory_id === item.memory_id) resetDraft()
  notice.value = '已删除。新会话不会再读取这条记忆。'
}
</script>

<template>
  <details ref="panel" class="memory">
    <summary>
      我的长期记忆
      <small aria-live="polite" :class="{ badge: count }">
        {{ count ? count + ' 条待确认' : processing ? '正在提取…' : '已保存 ' + items.length + ' 条' }}
      </small>
    </summary>
    <p>普通问答最多向所选模型发送 10 条已保存的记忆。请勿填写敏感信息。</p>
    <fieldset :disabled="busy">
      <div class="row">
        <label for="memory-mode">主动记忆</label>
        <select id="memory-mode" :value="mode" @change="changeMode">
          <option value="off">关闭</option>
          <option value="review">提取后由我确认</option>
          <option value="auto">自动保存新项</option>
        </select>
      </div>
      <small>开启后，普通聊天中可能包含个人背景的消息会单独再发给所选模型，可能产生额外费用。每轮最多提取 5 项。背景、目标各保留一条，替换需确认。兴趣、技能和项目可保留多条。</small>
      <div v-for="item in suggestions" :key="item.id" class="suggestion">
        <strong>{{ labels[item.field] }} · {{ item.action === 'UPDATE' ? '建议替换' : '建议新增' }}</strong>
        <p v-if="item.action === 'UPDATE'">当前记录　{{ items.find(i => i.memory_id === item.target_id)?.value }}</p>
        <p>新建议　{{ item.value }}</p>
        <div class="row">
          <button type="button" class="plain" @click="work(() => decide(item, false))">忽略</button>
          <button type="button" @click="work(() => decide(item, true))">
            {{ item.action === 'UPDATE' ? '确认替换' : '采纳建议' }}
          </button>
        </div>
      </div>
      <div class="items">
        <section v-for="group in groups" :key="group.key" class="group">
          <div class="groupHeading">
            <strong>{{ group.label }}</strong>
            <small v-if="!group.rows.length">未设置</small>
            <button v-if="!isSingle(group.key) || !group.rows.length" type="button" class="plain"
                    :aria-label="'添加' + group.label" @click="edit(group.key)">＋ 添加</button>
          </div>
          <div v-for="row in group.rows" :key="row.memory_id" class="item">
            <span>{{ row.value }}</span>
            <button class="plain" type="button" :aria-label="'编辑' + group.label + ' ' + row.value"
                    @click="edit(group.key, row)">编辑</button>
            <button class="plain remove" type="button" :aria-label="'删除' + group.label + ' ' + row.value"
                    @click="work(() => forget(row))">删除</button>
          </div>
        </section>
      </div>
      <form @submit.prevent="work(save)">
        <strong v-if="pending" role="status">提取结果尚未保存，请核对类别和内容</strong>
        <div class="row">
          <select v-model="field" :disabled="!!editing" aria-label="记忆类别">
            <option v-for="(label, key) in labels" :key="key" :value="key">{{ label }}</option>
          </select>
          <input ref="input" v-model="value" aria-label="记忆内容" maxlength="80"
                 required placeholder="手动填写，例如准备 AI Agent 面试">
        </div>
        <small v-if="current && value.trim() && current.value !== value.trim()">确认后将替换「{{ current.value }}」</small>
        <div class="row">
          <small>{{ value.length }} / 80</small>
          <button class="plain" type="button" @click="resetDraft">取消</button>
          <button :disabled="!value.trim() || current?.value === value.trim()">确认保存</button>
        </div>
      </form>
    </fieldset>
    <p v-if="error" role="alert">{{ error }}
      <button class="plain" type="button" :disabled="busy" @click="refresh">刷新记忆</button>
    </p>
    <p v-else-if="notice" role="status">{{ notice }}</p>
  </details>
</template>

<style scoped>
.memory { min-width: 0; padding: 12px 16px; background: #f3f8f5; border: 1px solid #dbe8e0; border-radius: 12px }
summary { display: flex; align-items: center; gap: 10px; font-weight: 600; cursor: pointer }
summary::-webkit-details-marker { display: none }
summary small { margin-left: auto; font-weight: 400 }
.badge { background: #d5ede0; color: #195643; border-radius: 12px; padding: 3px 9px }
.suggestion { background: white; border-left: 3px solid #36846a; padding: 12px; border-radius: 6px; overflow-wrap: anywhere }
.suggestion .row { justify-content: flex-end; margin-top: 8px }
.suggestion button { padding: 6px 12px }
#memory-mode { flex: 1; min-width: 0 }
summary::after { content: ''; width: 7px; height: 7px; margin-right: 9px; border: solid #396859; border-width: 0 2px 2px 0; transform: rotate(45deg) }
details[open] summary::after { transform: rotate(225deg); margin-top: 7px }
p { margin-top: 10px; font-size: 13px }
fieldset { margin-top: 12px }
.items { background: #fff; border-radius: 10px; padding: 0 12px }
.group { padding: 8px 0 }
.group + .group { border-top: 1px solid #e7eee9 }
.groupHeading, .item { display: flex; align-items: center; gap: 12px; font-size: 14px }
.groupHeading small { color: #647a72 }
.groupHeading button { margin-left: auto; padding: 4px 0 }
.item { line-height: 1.5; padding: 2px 0 }
.items { max-height: 360px; overflow: auto }
.item span { min-width: 0; flex: 1; overflow-wrap: anywhere }
.item button { padding: 6px 0 }
.remove { color: #994229 }
.row input { flex: 3; min-width: min(220px, 100%) }
.row select { min-width: 108px }
.row small { margin-right: auto }
@media (max-width: 520px) {
  .item { gap: 8px }
}
</style>
