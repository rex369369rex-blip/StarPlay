export const maxAttachments = 3
const maxImageBytes = 200 * 1024
const maxTextBytes = 32 * 1024
const textExtension = /\.(txt|md|json)$/i

function readBase64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result.split(',')[1])
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(blob)
  })
}

function toJpeg(image, maxSide) {
  const scale = Math.min(1, maxSide / Math.max(image.naturalWidth, image.naturalHeight))
  const canvas = document.createElement('canvas')
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale))
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale))
  const context = canvas.getContext('2d')
  context.fillStyle = '#fff'
  context.fillRect(0, 0, canvas.width, canvas.height)
  context.drawImage(image, 0, 0, canvas.width, canvas.height)
  return new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.8))
}

async function compressImage(file) {
  const url = URL.createObjectURL(file)
  try {
    const image = new Image()
    image.src = url
    await image.decode()
    let blob = await toJpeg(image, 1024)
    if (blob && blob.size > maxImageBytes) blob = await toJpeg(image, 512)
    if (!blob || blob.size > maxImageBytes) throw new Error('压缩后的图片超过 200 KiB')
    return await readBase64(blob)
  } finally {
    URL.revokeObjectURL(url)
  }
}

export async function prepareAttachment(file) {
  const name = file.name
  if (textExtension.test(name)) {
    if (file.size > maxTextBytes) throw new Error('文本附件最多 32 KiB')
    try {
      const content = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer())
      return { name, kind: 'text', content }
    } catch {
      throw new Error('无法按 UTF-8 读取文本附件')
    }
  }
  if (!file.type.startsWith('image/')) throw new Error('请选择图片或 .txt、.md、.json 文件')
  try {
    return { name, kind: 'image', content: await compressImage(file) }
  } catch (error) {
    if (error instanceof DOMException) throw new Error('无法读取图片')
    throw error
  }
}
