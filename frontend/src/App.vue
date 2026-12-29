<script setup lang="ts">
import { ref } from 'vue'
import { detectImage, type DetectionResult, type ImageModel } from './api/detection'
import VideoDetection from './components/VideoDetection.vue'
import ChatPanel from './components/ChatPanel.vue'

const tab = ref<'image' | 'video'>('image')
const file = ref<File | null>(null)
const model = ref<ImageModel>('cnn_detection')
const result = ref<DetectionResult | null>(null)
const loading = ref(false)
const error = ref('')

function clearFeedback() {
  result.value = null
  error.value = ''
}

function onFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  file.value = input.files?.[0] ?? null
  clearFeedback()
}

function reset() {
  file.value = null
  tab.value = 'image'
  clearFeedback()
}

async function submit(reportReady: () => Promise<void>) {
  const selectedFile = file.value
  if (!selectedFile || loading.value) return

  clearFeedback()
  loading.value = true

  try {
    const report = await detectImage(selectedFile, model.value)
    if (file.value !== selectedFile) return
    result.value = report
    await reportReady()
  } catch (err) {
    if (file.value !== selectedFile) return
    error.value = err instanceof Error ? err.message : '检测失败，请重试'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <main>
    <ChatPanel v-slot="{ reportReady }" @signed-out="reset">
      <section class="panel media">
        <h2>媒体检测</h2>
        <div class="tabs">
          <button :aria-pressed="tab === 'image'" @click="tab = 'image'">图片检测</button>
          <button :aria-pressed="tab === 'video'" @click="tab = 'video'">视频检测</button>
        </div>
        <div v-show="tab === 'image'">
          <form @submit.prevent="submit(reportReady)">
            <label for="image">上传图片</label>
            <input
              id="image"
              type="file"
              accept="image/jpeg,image/png"
              :disabled="loading"
              @change="onFileChange"
            />

            <label for="model">检测模型</label>
            <select id="model" v-model="model" :disabled="loading" @change="clearFeedback">
              <option value="cnn_detection">CNNDetection</option>
              <option value="universal_fake_detect">UniversalFakeDetect</option>
            </select>

            <button type="submit" :disabled="!file || loading">
              {{ loading ? '正在检测…' : '开始检测' }}
            </button>
          </form>

          <p v-if="error" role="alert">{{ error }}</p>

          <section v-if="result">
            <h3>检测结果</h3>
            <p>图片：{{ result.filename }}</p>
            <p>模型：{{ result.model }}</p>
            <p>合成分数（0–1）：{{ result.synthetic_score.toFixed(4) }}</p>
          </section>

        </div>
        <VideoDetection v-show="tab === 'video'" @report-ready="reportReady" />
        <small>手动检测完成后，可在「更多」的报告设置中关联到对话。</small>
      </section>
    </ChatPanel>
  </main>
</template>
