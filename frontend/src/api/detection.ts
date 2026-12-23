export type ImageModel = 'cnn_detection' | 'universal_fake_detect'

export interface DetectionResult {
  filename: string
  model: string
  synthetic_score: number
}

export async function detectImage(
  file: File,
  model: ImageModel,
): Promise<DetectionResult> {
  const form = new FormData()
  form.append('file', file)
  form.append('model', model)

  const response = await fetch('/detect/image', {
    method: 'POST',
    body: form,
  })

  if (!response.ok) {
    const error = await response.json().catch(() => null)
    const detail = error?.detail

    throw new Error(
      typeof detail === 'string' ? detail : `检测失败（HTTP ${response.status}）`,
    )
  }

  return response.json()
}