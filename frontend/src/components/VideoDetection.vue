<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import {
  getVideoJob,
  retryVideoJob,
  submitVideo,
  type JobStatus,
  type VideoJob,
  type VideoModel,
} from '../api/video'

const emit = defineEmits<{ reportReady: [] }>()

const modelNames: Record<VideoModel, string> = {
  d3: 'D3',
  aigvdet: 'AIGVDet',
}

const statusNames: Record<JobStatus, string> = {
  queued: '排队中',
  running: '检测中',
  succeeded: '已完成',
  failed: '检测失败',
}

const file = ref<File | null>(null)
const mode = ref<VideoModel | 'compare'>('d3')
const jobs = ref<VideoJob[]>([])
const errors = ref<string[]>([])
const pollError = ref('')
const sending = ref(false)
const refreshing = ref(false)
const previewUrl = ref('')
const player = ref<HTMLVideoElement | null>(null)
const canSeek = ref(false)

let pollTimer: number | undefined
let disposed = false

function isPending(job: VideoJob) {
  return job.status === 'queued' || job.status === 'running'
}

const hasPending = computed(() => jobs.value.some(isPending))
const busy = computed(() => sending.value || hasPending.value)

function onFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  file.value = input.files?.[0] ?? null
  jobs.value = []
  errors.value = []
  pollError.value = ''
  canSeek.value = false

  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
  previewUrl.value = file.value ? URL.createObjectURL(file.value) : ''
}

function schedulePoll() {
  if (!disposed && hasPending.value) {
    pollTimer = window.setTimeout(() => void refreshJobs(), 1500)
  }
}

async function refreshJobs() {
  if (disposed || refreshing.value || !hasPending.value) return

  window.clearTimeout(pollTimer)
  refreshing.value = true
  pollError.value = ''

  try {
    const nextJobs = await Promise.all(
      jobs.value.map((job) => isPending(job) ? getVideoJob(job.job_id) : job),
    )
    if (disposed) return
    if (nextJobs.some((job, i) => job.status === 'succeeded' && jobs.value[i]?.status !== 'succeeded')) {
      emit('reportReady')
    }
    jobs.value = nextJobs
    schedulePoll()
  } catch {
    pollError.value = '查询进度失败，请重新查询'
  } finally {
    refreshing.value = false
  }
}

async function submit() {
  const selectedFile = file.value
  if (!selectedFile || busy.value) return

  const models: VideoModel[] = mode.value === 'compare'
    ? ['d3', 'aigvdet']
    : [mode.value]

  sending.value = true
  jobs.value = []
  errors.value = []
  pollError.value = ''

  try {
    for (const model of models) {
      if (disposed) break

      try {
        const receipt = await submitVideo(selectedFile, model)
        jobs.value.push({
          ...receipt,
          model,
          attempts: 0,
          result: null,
          error: null,
        })
      } catch (error) {
        const message = error instanceof Error ? error.message : '提交失败'
        errors.value.push(`${modelNames[model]}：${message}`)
      }
    }
  } finally {
    sending.value = false
  }

  schedulePoll()
}

async function retry(job: VideoJob) {
  if (busy.value) return

  sending.value = true
  errors.value = []

  try {
    await retryVideoJob(job.job_id)
    job.status = 'queued'
    job.error = null
    schedulePoll()
  } catch (error) {
    errors.value.push(error instanceof Error ? error.message : '重试失败')
  } finally {
    sending.value = false
  }
}

function seekTo(seconds: number) {
  if (player.value && canSeek.value) {
    player.value.currentTime = seconds
  }
}

onBeforeUnmount(() => {
  disposed = true
  window.clearTimeout(pollTimer)
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
})
</script>

<template>
  <section>
    <form @submit.prevent="submit">
      <label for="video-file">上传 MP4</label>
      <input
        id="video-file"
        type="file"
        accept=".mp4,video/mp4"
        :disabled="busy"
        @change="onFileChange"
      />

      <label for="video-model">视频检测模型</label>
      <select id="video-model" v-model="mode" :disabled="busy">
        <option value="d3">D3</option>
        <option value="aigvdet">AIGVDet</option>
        <option value="compare">双模型对比</option>
      </select>

      <button type="submit" :disabled="!file || busy">
        {{ sending ? '正在提交…' : '提交视频检测' }}
      </button>
    </form>

    <video
      v-if="previewUrl"
      ref="player"
      :src="previewUrl"
      controls
      preload="metadata"
      @loadedmetadata="canSeek = true"
    ></video>

    <p v-for="message in errors" :key="message" role="alert">{{ message }}</p>

    <div v-if="pollError">
      <p role="alert">{{ pollError }}</p>
      <button type="button" :disabled="refreshing" @click="refreshJobs">
        重新查询
      </button>
    </div>

    <article v-for="job in jobs" :key="job.job_id">
      <h3>{{ modelNames[job.model] }}</h3>
      <p role="status">{{ statusNames[job.status] }} · 已尝试 {{ job.attempts }} 次</p>

      <template v-if="job.result">
        <p>原始分数：{{ job.result.raw_score.toFixed(4) }}</p>
        <p>
          {{ job.result.score_direction === 'lower_more_synthetic'
            ? '分数越低，合成倾向越强'
            : '分数越高，合成倾向越强' }}
        </p>
        <p>采样帧数：{{ job.result.sampled_frames }}</p>
        <p>
          采样范围
          <button
            type="button"
            :disabled="!canSeek"
            @click="seekTo(job.result.first_sample_seconds)"
          >
            {{ job.result.first_sample_seconds.toFixed(2) }} 秒
          </button>
          至
          <button
            type="button"
            :disabled="!canSeek"
            @click="seekTo(job.result.last_sample_seconds)"
          >
            {{ job.result.last_sample_seconds.toFixed(2) }} 秒
          </button>
        </p>
      </template>

      <template v-if="job.status === 'failed'">
        <p role="alert">{{ job.error || '视频检测失败' }}</p>
        <button
          v-if="job.attempts < 3"
          type="button"
          :disabled="busy"
          @click="retry(job)"
        >
          重试 {{ modelNames[job.model] }}
        </button>
        <p v-else>已达到 3 次尝试上限</p>
      </template>
    </article>
  </section>
</template>

<style scoped>
video {
  display: block;
  width: 100%;
  margin-top: 16px;
}

article {
  margin-top: 16px;
  padding: 12px;
  border: 1px solid #d9e0ea;
  border-radius: 8px;
}
</style>
