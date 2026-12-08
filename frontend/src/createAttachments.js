export const maxAttachments = 3
export const attachmentAccept = '.jpg,.jpeg,.png,.webp,.avif,.txt,.md,.json'

export async function prepareAttachment(file) {
  const extension = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
  const image = ['.jpg', '.jpeg', '.png', '.webp', '.avif'].includes(extension)
  if (!image && !['.txt', '.md', '.json'].includes(extension)) {
    throw new Error('请选择 JPG、JPEG、PNG、WebP、AVIF、TXT、MD 或 JSON 文件')
  }
  const max = image ? 5 : 1
  if (file.size > max * 1024 * 1024) throw new Error(`${image ? '图片' : '文本'}最大 ${max} MB`)
  return { name: file.name, file }
}
