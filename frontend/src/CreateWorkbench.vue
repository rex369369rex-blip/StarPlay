<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { checkPreview, publishCreation, streamCreation, submitCreation } from './create'
import { attachmentAccept, maxAttachments, prepareAttachment } from './createAttachments'
import PublishGameForm from './PublishGameForm.vue'

const props = defineProps({ user: { type: Object, required: true } })
const storageKey = 'starplay:create:' + props.user.id
const input = ref('')
const idea = ref('')
const attachments = ref([])
const sentAttachments = ref([])
const attachmentError = ref('')
const preparingAttachments = ref(false)
const task = ref(null)
const busy = ref(false)
const statusError = ref('')
const submitError = ref('')
const previewError = ref('')
const previewUrl = ref('')
const previewLoading = ref(false)
const previewVersion = ref(0)
const composer = ref(null)
const chat = ref(null)
const releaseForm = ref(null)
let timer
let subscription
let cursor = ''
let disposed = false
let attachmentSelection = 0

const isRunning = computed(() => ['pending', 'generating'].includes(task.value?.status))
const composerDisabled = computed(() => busy.value || isRunning.value || Boolean(task.value && !task.value.status))
const hasDraft = computed(() => task.value?.status === 'preview_ready')
const isPublished = computed(() => task.value?.status === 'published')
const title = computed(() => task.value?.draft?.title)
const selectedVersion = computed(() => task.value?.version)
const stages = {
  pending: '等待生成',
  generating: '正在生成',
  planning: '正在策划',
  writing: '正在写代码',
  testing: '正在测试',
  reviewing: '正在审核',
  preparing_preview: '正在准备预览',
  preview_ready: '预览已就绪',
  published: '已发布',
  failed: '生成失败',
}
const completedStages = {
  planning: '策划完成',
  writing: '代码已生成',
  testing: '测试通过',
  reviewing: '审核通过',
  preparing_preview: '预览已就绪',
}
const statusLabel = computed(() => stages[task.value?.status] || '等待预览')
const progress = computed(() => {
  const summary = task.value?.progress?.map((step) => ({
    label: step.state === 'skipped' && step.stage === 'testing' ? '测试环境不可用，转入代码审核'
      : step.state === 'failed' && step.stage === 'testing' ? '测试未通过'
      : step.state === 'failed' && step.stage === 'reviewing' ? '审核未通过'
      : step.state === 'done' ? completedStages[step.stage]
      : step.stage === 'writing' && step.attempt ? '正在修复代码（第 ' + step.attempt + ' 次）' : stages[step.stage],
    state: step.state,
  })).filter((step) => step.label)
  if (summary?.length) return summary
  if (!task.value) return []
  return [{ label: statusLabel.value, state: isRunning.value ? 'active' : task.value.status }]
})

function remember() {
  try {
    if (task.value) {
      sessionStorage.setItem(storageKey, JSON.stringify({
        id: task.value.task_id, idea: idea.value, attachments: sentAttachments.value,
      }))
    } else sessionStorage.removeItem(storageKey)
  } catch {
    // The workspace remains usable when browser storage is unavailable.
  }
}

function reset() {
  clearTimeout(timer)
  subscription?.abort()
  cursor = ''
  task.value = null
  idea.value = ''
  input.value = ''
  attachmentSelection++
  attachments.value = []
  sentAttachments.value = []
  attachmentError.value = ''
  preparingAttachments.value = false
  statusError.value = ''
  submitError.value = ''
  previewError.value = ''
  previewUrl.value = ''
  previewLoading.value = false
  if (location.search) history.replaceState(null, '', location.pathname)
  remember()
  void nextTick(() => composer.value?.focus())
}

async function addAttachments(event) {
  const files = [...event.target.files]
  event.target.value = ''
  if (!files.length || preparingAttachments.value) return
  attachmentError.value = ''
  const slots = maxAttachments - attachments.value.length
  if (files.length > slots) attachmentError.value = '每次最多添加 3 个附件。'
  const selection = ++attachmentSelection
  preparingAttachments.value = true
  const outcomes = await Promise.allSettled(files.slice(0, slots).map(prepareAttachment))
  if (disposed || selection !== attachmentSelection) return
  preparingAttachments.value = false
  const errors = [attachmentError.value]
  for (const [index, outcome] of outcomes.entries()) {
    if (outcome.status === 'fulfilled') attachments.value.push(outcome.value)
    else errors.push(files[index].name + ' · ' + outcome.reason.message)
  }
  attachmentError.value = errors.filter(Boolean).join(' ')
}

async function loadPreview(snapshot) {
  const expectedId = snapshot.task_id
  previewLoading.value = true
  previewError.value = ''
  try {
    const url = await checkPreview(snapshot)
    if (disposed || task.value?.task_id !== expectedId) return
    previewUrl.value = url
    previewVersion.value++
  } catch {
    if (task.value?.task_id === expectedId) previewError.value = '游戏预览加载失败，请重新加载。'
  } finally {
    if (task.value?.task_id === expectedId) previewLoading.value = false
  }
}

async function connectTask(id, { reloadPreview = false, retries = 0 } = {}) {
  clearTimeout(timer)
  subscription?.abort()
  const connection = new AbortController()
  subscription = connection
  statusError.value = ''
  let terminal = false
  try {
    await streamCreation(id, cursor, connection.signal, async (event, data, eventId) => {
      if (connection.signal.aborted || disposed || task.value?.task_id !== id) return
      if (event === 'stream_error') {
        throw Object.assign(new Error(data.error), { status: data.retryable ? 503 : 404 })
      }
      if (event === 'stage') {
        const steps = [...(task.value.progress || [])]
        const index = steps.findIndex((step) => step.stage === data.stage && step.attempt === data.attempt)
        if (index < 0) steps.push(data)
        else steps[index] = data
        task.value = { ...task.value, status: 'generating', progress: steps }
      } else if (['preview_ready', 'failed', 'published'].includes(event)) {
        terminal = true
        task.value = { ...task.value, ...data }
        if (data.preview_url && (!previewUrl.value || reloadPreview)) await loadPreview(data)
      }
      if (eventId) cursor = eventId
    })
    if (!terminal) throw new Error('生成进度连接已断开。')
  } catch (error) {
    if (connection.signal.aborted || disposed || task.value?.task_id !== id) return
    if (retries < 4 && (!error.status || error.status >= 500)) {
      timer = setTimeout(() => connectTask(id, { reloadPreview, retries: retries + 1 }), 800 * (retries + 1))
    } else {
      statusError.value = error.message
    }
  }
}

async function start(text, selected = attachments.value, reuseAttachmentsFrom) {
  const prompt = text.trim()
  if (!prompt || busy.value || isRunning.value || preparingAttachments.value) return
  // A disconnected stream can leave the task running on the server.
  if (task.value && !['failed', 'published', 'preview_ready'].includes(task.value.status)) return
  const previousTask = task.value
  busy.value = true
  submitError.value = ''
  try {
    const source = hasDraft.value || isPublished.value ? task.value.task_id : task.value?.source_task_id
    const names = (reuseAttachmentsFrom ? sentAttachments.value : selected).map(({ name }) => ({ name }))
    const created = await submitCreation(prompt, task.value?.conversation_id, selected, source, reuseAttachmentsFrom)
    if (disposed) return
    reset()
    idea.value = prompt
    sentAttachments.value = names
    task.value = created
    if (source) history.replaceState(null, '', '/create?' + new URLSearchParams({ work: created.task_id }))
    remember()
    void connectTask(created.task_id)
  } catch (error) {
    if (!disposed && task.value === previousTask) {
      input.value = prompt
      submitError.value = error.message
    }
  } finally {
    busy.value = false
  }
}

async function publish(metadata) {
  const id = task.value.task_id
  const result = await publishCreation(id, metadata)
  if (!disposed && task.value?.task_id === id) {
    task.value = { ...task.value, ...result }
  }
}

onMounted(() => {
  document.title = '创作工作台 · 星游工坊'
  const query = new URLSearchParams(location.search)
  if (query.has('new')) {
    reset()
    return
  }
  const selected = query.get('work')
  let saved
  try {
    saved = JSON.parse(sessionStorage.getItem(storageKey))
  } catch {
    // A selected work remains available independently of tab storage.
  }
  const id = selected || saved?.id
  if (!id) return
  task.value = { task_id: id }
  if (saved?.id === id) {
    idea.value = saved.idea || ''
    sentAttachments.value = (saved.attachments || []).map(({ name }) => ({ name }))
  }
  void connectTask(id)
})
onUnmounted(() => {
  disposed = true
  clearTimeout(timer)
  subscription?.abort()
})
</script>

<template>
  <main class="workbench">
    <aside class="workbench-rail" aria-label="创作导航">
      <a class="brand" href="/" aria-label="星游工坊首页"><span class="brand-mark" aria-hidden="true"></span>星游工坊</a>
      <button class="workbench-button workbench-new" type="button" :disabled="busy || isRunning" @click="reset">＋ 新建创作</button>
      <button v-if="idea" class="workbench-thread" type="button" aria-current="true" :title="idea"
        @click="chat?.scrollTo({ top: 0 })">{{ idea }}</button>
      <a class="workbench-account" href="/works">我的作品</a>
    </aside>
    <section class="workbench-conversation" aria-labelledby="workbench-title">
      <header class="workbench-top"><h1 id="workbench-title">创作工作台</h1></header>
      <div ref="chat" class="workbench-chat">
        <div v-if="!task" class="workbench-hero">
          <h2>你想做什么游戏？</h2>
          <p>描述玩法、操作方式和胜利条件。</p>
        </div>
        <template v-else>
          <p v-if="idea" class="workbench-message">{{ idea }}</p>
          <ul v-if="sentAttachments.length" class="workbench-attachments workbench-sent-attachments" aria-label="已提交附件">
            <li v-for="(file, index) in sentAttachments" :key="index" :title="file.name">{{ file.name }}</li>
          </ul>
          <p class="workbench-assistant"><span aria-hidden="true">✦</span> 创作助手</p>
          <ol class="workbench-timeline" aria-label="任务进度" aria-live="polite">
            <li v-for="(step, index) in progress" :key="index" :data-state="step.state"
              :aria-current="step.state === 'active' ? 'step' : undefined">{{ step.label }}</li>
          </ol>
          <div v-if="statusError || task.status === 'failed'" class="workbench-result workbench-error" role="alert">
            <p>{{ statusError || task.error || '游戏生成失败，请重新提交创意。' }}</p>
            <button v-if="statusError" class="workbench-button" type="button" @click="connectTask(task.task_id)">重新连接</button>
            <button v-else class="workbench-button" type="button" :disabled="busy || !idea"
              @click="start(idea, [], task.task_id)">重新生成</button>
          </div>
          <p v-else-if="hasDraft && previewUrl" class="workbench-result">游戏已生成。请在预览区试玩，满意后确认发布。</p>
          <p v-else-if="isPublished" class="workbench-result">
            作品已发布。<a :href="'/games/' + task.game_slug">查看公开作品</a>
          </p>
        </template>
      </div>
      <div class="workbench-compose">
        <form @submit.prevent="start(input)">
          <textarea ref="composer" v-model="input" aria-label="游戏创意" rows="2" maxlength="2000"
            :placeholder="selectedVersion ? '描述你想继续修改的内容…' : '输入游戏创意…'"
            :disabled="composerDisabled" required></textarea>
          <ul v-if="attachments.length" class="workbench-attachments" aria-label="已选附件">
            <li v-for="(file, index) in attachments" :key="index">
              <span :title="file.name">{{ file.name }}</span>
              <button type="button" :disabled="composerDisabled || preparingAttachments"
                :aria-label="'移除 ' + file.name" @click="attachments.splice(index, 1)">×</button>
            </li>
          </ul>
          <p v-if="attachmentError" class="workbench-error" role="alert">{{ attachmentError }}</p>
          <p v-if="submitError" class="workbench-error" role="alert">{{ submitError }}</p>
          <div class="workbench-controls">
            <label class="workbench-button workbench-attachment-picker">
              {{ preparingAttachments ? '正在处理附件…' : '＋ 添加附件' }}
              <input type="file" :accept="attachmentAccept" multiple aria-label="添加图片或文本附件"
                :disabled="composerDisabled || preparingAttachments || attachments.length >= maxAttachments"
                @change="addAttachments">
            </label>
            <button class="workbench-button workbench-primary" type="submit"
              :disabled="composerDisabled || preparingAttachments || !input.trim()">
              {{ busy ? '正在提交…' : '发送 ↑' }}
            </button>
          </div>
        </form>
      </div>
    </section>
    <section class="workbench-preview" aria-labelledby="workbench-preview-title">
      <header class="workbench-top">
        <h2 id="workbench-preview-title">游戏预览</h2>
        <div class="workbench-toolbar">
          <button class="workbench-button" type="button" :disabled="(!hasDraft && !isPublished) || previewLoading"
            @click="connectTask(task.task_id, { reloadPreview: true })">↻ 重新加载</button>
          <button class="workbench-button workbench-primary" type="button" :disabled="!hasDraft || !previewUrl"
            @click="releaseForm?.open()">发布游戏</button>
        </div>
      </header>
      <div class="workbench-preview-main">
        <div class="workbench-preview-bar">
          <strong>{{ hasDraft || previewUrl ? 'index.html' : '等待生成文件' }}</strong>
          <span class="workbench-state" :data-state="task?.status" role="status">
            {{ selectedVersion ? 'v' + selectedVersion + ' · ' : '' }}{{ hasDraft ? '草稿 · 待发布' : statusLabel }}
          </span>
        </div>
        <div class="workbench-stage">
          <iframe v-if="previewUrl" :key="previewVersion" :src="previewUrl" :title="title || '游戏预览'"
            sandbox="allow-scripts allow-same-origin allow-pointer-lock" referrerpolicy="no-referrer"></iframe>
          <div v-else class="workbench-preview-empty">
            <strong v-if="previewLoading">正在加载游戏预览…</strong>
            <strong v-else-if="previewError" role="alert">{{ previewError }}</strong>
            <strong v-else-if="task?.status === 'failed'">本次生成未完成</strong>
            <a v-else-if="isPublished" :href="'/games/' + task.game_slug">打开已发布作品</a>
            <template v-else><strong>预览将在这里打开</strong><span>文件就绪后自动加载</span></template>
          </div>
        </div>
        <p v-if="previewError && previewUrl" class="workbench-error" role="alert">{{ previewError }}</p>
        <footer v-else-if="previewUrl && title" class="workbench-preview-note">{{ title }}</footer>
      </div>
    </section>
    <PublishGameForm ref="releaseForm" :draft="task?.draft" :publish="publish" />
  </main>
</template>

<style src="./workbench.css"></style>
