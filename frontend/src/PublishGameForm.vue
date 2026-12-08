<script setup>
import { computed, onUnmounted, ref } from 'vue'
import { defaultCover } from './create'

const props = defineProps({
  draft: { type: Object, default: null },
  publish: { type: Function, required: true },
})
const dialog = ref(null)
const fileInput = ref(null)
const title = ref('')
const description = ref('')
const tags = ref('')
const file = ref(null)
const cover = ref('')
const error = ref('')
const coverError = ref('')
const busy = ref(false)
const checkingCover = ref(false)
let coverSelection = 0

const coverSource = computed(() => cover.value || props.draft?.cover_url || defaultCover)
const parsedTags = computed(() => [...new Set(tags.value.split(/[,，、]/).map((item) => item.trim()).filter(Boolean))])
const edited = computed(() => Boolean(title.value.trim() || description.value.trim() || parsedTags.value.length || file.value))

function clearCover() {
  coverSelection++
  if (cover.value) URL.revokeObjectURL(cover.value)
  file.value = null
  cover.value = ''
  coverError.value = ''
  checkingCover.value = false
  if (fileInput.value) fileInput.value.value = ''
}

async function selectCover(event) {
  const selected = event.target.files[0]
  if (!selected) return
  const selection = ++coverSelection
  checkingCover.value = true
  coverError.value = ''
  error.value = ''
  const url = URL.createObjectURL(selected)
  try {
    const image = new Image()
    image.src = url
    await image.decode()
    if (coverSelection !== selection) return
    if (!['image/png', 'image/jpeg', 'image/webp', 'image/avif'].includes(selected.type)) throw new Error()
    if (cover.value) URL.revokeObjectURL(cover.value)
    file.value = selected
    cover.value = url
  } catch {
    if (coverSelection !== selection) return
    coverError.value = '无法读取封面，请选择 PNG、JPEG、WebP 或 AVIF 图片。'
    event.target.value = ''
  } finally {
    if (url !== cover.value) URL.revokeObjectURL(url)
    if (coverSelection === selection) checkingCover.value = false
  }
}

function open() {
  clearCover()
  error.value = ''
  title.value = props.draft?.title || ''
  description.value = props.draft?.description || ''
  tags.value = props.draft?.tags?.join('，') || ''
  dialog.value.showModal()
}

async function submit() {
  if (busy.value || checkingCover.value) return
  error.value = ''
  let metadata
  if (props.draft) {
    if (!title.value.trim() || !description.value.trim()) {
      error.value = '请填写标题和简介。'
      return
    }
    metadata = new FormData()
    metadata.set('title', title.value.trim())
    metadata.set('description', description.value.trim())
    for (const tag of parsedTags.value) metadata.append('tags', tag)
    if (file.value) metadata.set('cover', file.value)
  } else if (edited.value) {
    error.value = '当前服务只支持按原始信息发布。清空本次编辑后可继续。'
    return
  }
  busy.value = true
  try {
    await props.publish(metadata)
    dialog.value?.close()
  } catch (failure) {
    error.value = failure.message
  } finally {
    busy.value = false
  }
}

onUnmounted(clearCover)
defineExpose({ open })
</script>

<template>
  <dialog ref="dialog" class="workbench-release" aria-labelledby="release-heading"
    @cancel="busy && $event.preventDefault()" @close="clearCover">
    <header class="workbench-release-header">
      <h2 id="release-heading">发布游戏</h2>
      <p>编辑玩家在首页看到的作品信息。</p>
    </header>
    <form @submit.prevent="submit" @input="error = ''">
      <div class="workbench-release-body">
        <div class="workbench-release-fields">
          <div>
            <label for="release-title">标题</label>
            <input id="release-title" v-model="title" type="text" maxlength="100" :required="Boolean(draft)"
              :placeholder="draft ? '' : '发布时沿用生成标题'" :disabled="busy" autofocus>
          </div>
          <div>
            <label for="release-description">简介</label>
            <textarea id="release-description" v-model="description" rows="3" maxlength="500" :required="Boolean(draft)"
              :placeholder="draft ? '' : '发布时沿用生成简介'" :disabled="busy"></textarea>
          </div>
          <div>
            <div class="workbench-cover-label">
              <label for="release-cover">封面</label>
              <button v-if="cover" type="button" class="workbench-button" :disabled="busy" @click="clearCover">恢复默认</button>
            </div>
            <input id="release-cover" ref="fileInput" type="file" accept="image/png,image/jpeg,image/webp,image/avif"
              :disabled="busy" @change="selectCover">
            <p v-if="coverError" class="workbench-error" role="alert">{{ coverError }}</p>
          </div>
          <div>
            <label for="release-tags">标签</label>
            <input id="release-tags" v-model="tags" type="text" placeholder="用逗号分隔标签" :disabled="busy">
          </div>
        </div>
        <section aria-labelledby="release-preview-heading">
          <h3 id="release-preview-heading">作品卡片预览</h3>
          <article class="workbench-release-card">
            <img :src="coverSource" alt="">
            <div class="workbench-release-card-body">
              <strong>{{ title.trim() || '游戏标题' }}</strong>
              <p v-if="description.trim()">{{ description.trim() }}</p>
              <ul v-if="parsedTags.length" class="game-tags" aria-label="游戏标签">
                <li v-for="tag in parsedTags" :key="tag">{{ tag }}</li>
              </ul>
            </div>
          </article>
        </section>
      </div>
      <footer class="workbench-release-actions">
        <p v-if="error" class="workbench-error" role="alert">{{ error }}</p>
        <p v-else-if="!draft">当前可预览表单改动，发布时沿用生成信息。</p>
        <div class="workbench-toolbar">
          <button type="button" class="workbench-button" :disabled="busy" @click="dialog.close()">取消</button>
          <button type="submit" class="workbench-button workbench-primary" :disabled="busy || checkingCover">
            {{ busy ? '正在发布…' : '确认发布' }}
          </button>
        </div>
      </footer>
    </form>
  </dialog>
</template>
