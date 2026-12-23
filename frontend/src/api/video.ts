export type VideoModel = 'd3' | 'aigvdet'
export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed'

export interface VideoResult {
  raw_score: number
  score_direction: 'lower_more_synthetic' | 'higher_more_synthetic'
  sampled_frames: number
  first_sample_seconds: number
  last_sample_seconds: number
}

export interface VideoJob {
  job_id: string
  model: VideoModel
  status: JobStatus
  attempts: number
  result: VideoResult | null
  error: string | null
}

interface JobReceipt {
  job_id: string
  status: 'queued'
}

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, options)

  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new Error(
      typeof body?.detail === 'string'
        ? body.detail
        : `请求失败（HTTP ${response.status}）`,
    )
  }

  return response.json()
}

export function submitVideo(file: File, model: VideoModel): Promise<JobReceipt> {
  const form = new FormData()
  form.append('file', file)
  form.append('model', model)

  return request('/detect/video', { method: 'POST', body: form })
}

export function getVideoJob(jobId: string): Promise<VideoJob> {
  return request(`/detect/video/jobs/${encodeURIComponent(jobId)}`)
}

export function retryVideoJob(jobId: string): Promise<JobReceipt> {
  return request(`/detect/video/jobs/${encodeURIComponent(jobId)}/retry`, {
    method: 'POST',
  })
}