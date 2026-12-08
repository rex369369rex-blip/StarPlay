<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { checkPreview, fetchCreation, publishCreation, submitCreation } from './create'
import PublishGameForm from './PublishGameForm.vue'

const props = defineProps({ user: { type: Object, required: true } })
const storageKey = 'starplay:create:' + props.user.id
const input = ref('')
const idea = ref('')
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
let disposed = false

const isRunning = computed(() => ['pending', 'generating'].includes(task.value?.status))
const composerDisabled = computed(() => busy.value || isRunning.value || Boolean(task.value && !task.value.status))
const hasDraft = computed(() => task.value?.status === 'preview_ready')
const isPublished = computed(() => task.value?.status === 'published')
const title = computed(() => task.value?.draft?.title)
const stages = {
  pending: '等待生成',
  generating: '正在生成',
  planning: '正在策划',
  writing: '正在写代码',
  reviewing: '正在审核',
  preparing_preview: '正在准备预览',
  preview_ready: '预览已就绪',
  published: '已发布',
  failed: '生成失败',
}
const completedStages = {
  planning: '策划完成',
  writing: '代码已生成',
  reviewing: '审核通过',
  preparing_preview: '预览已就绪',
}
const statusLabel = computed(() => stages[task.value?.status] || '等待预览')
const progress = computed(() => {
  const summary = task.value?.progress?.map((step) => ({
    label: step.state === 'done' ? completedStages[step.stage] : stages[step.stage], state: step.state,
  })).filter((step) => step.label)
  if (summary?.length && (isRunning.value || hasDraft.value)) return summary
  if (!task.value) return []
  return [{ label: statusLabel.value, state: isRunning.value ? 'active' : task.value.status }]
})

function remember() {
  try {
    if (task.value) sessionStorage.setItem(storageKey, JSON.stringify({ id: task.value.task_id, idea: idea.value }))
    else sessionStorage.removeItem(storageKey)
  } catch {
    // The workspace remains usable when browser storage is unavailable.
  }
}

function reset() {
  clearTimeout(timer)
  task.value = null
  idea.value = ''
  input.value = ''
  statusError.value = ''
  submitError.value = ''
  previewError.value = ''
  previewUrl.value = ''
  previewLoading.value = false
  remember()
  void nextTick(() => composer.value?.focus())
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

async function refreshTask(id, { reloadPreview = false } = {}) {
  clearTimeout(timer)
  statusError.value = ''
  try {
    const result = await fetchCreation(id)
    if (disposed || task.value?.task_id !== id) return
    task.value = result
    if (result.status === 'preview_ready' && (!previewUrl.value || reloadPreview)) {
      await loadPreview(result)
    }
    if (!disposed && task.value?.task_id === id && isRunning.value) {
      timer = setTimeout(() => refreshTask(id), 1500)
    }
  } catch (error) {
    if (!disposed && task.value?.task_id === id) statusError.value = error.message
  }
}

async function start(text) {
  const prompt = text.trim()
  if (!prompt || busy.value || isRunning.value) return
  // A network error while polling can leave the task running on the server.
  if (task.value && !['failed', 'published', 'preview_ready'].includes(task.value.status)) return
  const previousTask = task.value
  busy.value = true
  submitError.value = ''
  try {
    const created = await submitCreation(prompt)
    if (disposed) return
    reset()
    idea.value = prompt
    task.value = created
    remember()
    void refreshTask(created.task_id)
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
    task.value = { ...task.value, ...result, progress: null }
  }
}

onMounted(() => {
  document.title = '创作工作台 · 星游工坊'
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey))
    if (!saved?.id) return
    task.value = { task_id: saved.id }
    idea.value = saved.idea || ''
    void refreshTask(saved.id)
  } catch {
    // An invalid or unavailable saved task is equivalent to an empty workbench.
  }
})
onUnmounted(() => {
  disposed = true
  clearTimeout(timer)
})
</script>

<template>
  <main class="workbench">
    <aside class="workbench-rail" aria-label="创作导航">
      <a class="brand" href="/" aria-label="星游工坊首页"><span class="brand-mark" aria-hidden="true"></span>星游工坊</a>
      <button class="workbench-button workbench-new" type="button" :disabled="busy || isRunning" @click="reset">＋ 新建创作</button>
      <button v-if="idea" class="workbench-thread" type="button" aria-current="true" :title="idea"
        @click="chat?.scrollTo({ top: 0 })">{{ idea }}</button>
      <a class="workbench-account" href="/profile" title="我的账号">我的账号</a>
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
          <p class="workbench-assistant"><span aria-hidden="true">✦</span> 创作助手</p>
          <ol class="workbench-timeline" aria-label="任务进度" aria-live="polite">
            <li v-for="(step, index) in progress" :key="index" :data-state="step.state"
              :aria-current="step.state === 'active' ? 'step' : undefined">{{ step.label }}</li>
          </ol>
          <div v-if="statusError || task.status === 'failed'" class="workbench-result workbench-error" role="alert">
            <p>{{ statusError || task.error || '游戏生成失败，请重新提交创意。' }}</p>
            <button v-if="statusError" class="workbench-button" type="button" @click="refreshTask(task.task_id)">重新查询</button>
            <button v-else class="workbench-button" type="button" :disabled="busy || !idea" @click="start(idea)">重新生成</button>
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
            placeholder="输入游戏创意…" :disabled="composerDisabled" required></textarea>
          <p v-if="submitError" class="workbench-error" role="alert">{{ submitError }}</p>
          <div class="workbench-controls">
            <button class="workbench-button workbench-primary" type="submit" :disabled="composerDisabled || !input.trim()">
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
          <button class="workbench-button" type="button" :disabled="!hasDraft || previewLoading"
            @click="refreshTask(task.task_id, { reloadPreview: true })">↻ 重新加载</button>
          <button class="workbench-button workbench-primary" type="button" :disabled="!hasDraft || !previewUrl"
            @click="releaseForm?.open()">发布游戏</button>
        </div>
      </header>
      <div class="workbench-preview-main">
        <div class="workbench-preview-bar">
          <strong>{{ hasDraft || previewUrl ? 'index.html' : '等待生成文件' }}</strong>
          <span class="workbench-state" :data-state="task?.status" role="status">
            {{ hasDraft ? '草稿 · 待发布' : statusLabel }}
          </span>
        </div>
        <div class="workbench-stage">
          <iframe v-if="previewUrl" :key="previewVersion" :src="previewUrl" :title="title || '游戏预览'"
            sandbox="allow-scripts allow-pointer-lock" referrerpolicy="no-referrer"></iframe>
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
