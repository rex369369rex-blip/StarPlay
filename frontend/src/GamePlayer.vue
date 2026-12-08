<script setup>
import { nextTick, ref } from 'vue'
import { gameRequest } from './games'

const props = defineProps({
  game: { type: Object, required: true },
})
const emit = defineEmits(['played'])
const entry = ref('')
const player = ref(null)
const startButton = ref(null)
const frame = ref(null)
const busy = ref(false)
const launchFailed = ref(false)
const error = ref('')
let pendingPlay

async function recordPlay(operation) {
  const path = `games/${props.game.slug}/plays`
  try {
    const { play_count } = await gameRequest(path, { method: 'POST', body: operation })
    emit('played', play_count)
  } catch (failure) {
    if (failure.status && failure.status < 500) return
    try {
      const { play_count } = await gameRequest(path, { method: 'POST', body: operation })
      emit('played', play_count)
    } catch {
      // A count failure must not interrupt the running game.
    }
  }
}

async function launch({ reload = false } = {}) {
  if (busy.value) return
  busy.value = true
  launchFailed.value = false
  error.value = ''
  try {
    if (!reload) pendingPlay ??= { id: crypto.randomUUID() }
    const { entry_url } = await gameRequest(`games/${props.game.slug}/play`)
    const url = new URL(entry_url)
    if (!['http:', 'https:'].includes(url.protocol) || url.origin === window.location.origin ||
        !url.pathname.startsWith(`/games/${props.game.slug}/`)) {
      throw new Error('Invalid game entry')
    }
    // A cross-origin iframe cannot expose its HTTP status to the player.
    const response = await fetch(url, {
      headers: { Range: 'bytes=0-0' },
      credentials: 'omit',
      referrerPolicy: 'no-referrer',
      redirect: 'error',
      signal: AbortSignal.timeout(10000),
    })
    if (response.body) await response.body.cancel().catch(() => {})
    if (!response.ok || !response.headers.get('Content-Type')?.startsWith('text/html')) {
      throw new Error('Game entry unavailable')
    }
    entry.value = ''
    await nextTick()
    entry.value = url.href
    if (pendingPlay) {
      void recordPlay(pendingPlay)
      pendingPlay = null
    }
    await nextTick()
    frame.value?.focus()
  } catch {
    entry.value = ''
    launchFailed.value = true
    await nextTick()
    startButton.value?.focus()
  } finally {
    busy.value = false
  }
}

async function close() {
  if (document.fullscreenElement === player.value) await document.exitFullscreen().catch(() => {})
  entry.value = ''
  launchFailed.value = false
  error.value = ''
  await nextTick()
  startButton.value?.focus()
}

async function fullscreen() {
  try {
    if (document.fullscreenElement === player.value) await document.exitFullscreen()
    else await player.value.requestFullscreen()
  } catch {
    error.value = '暂时无法切换全屏。'
  }
}
</script>

<template>
  <div class="game-player" ref="player">
    <figure v-if="!entry" class="game-preview">
      <img :src="game.cover_url" :alt="game.title + '封面'" width="800" height="450" />
      <div class="play-overlay">
        <p v-if="launchFailed" class="play-load-error" role="alert">游戏加载失败</p>
        <button ref="startButton" type="button" class="primary-action play-start" :disabled="busy" @click="launch()">
          <span aria-hidden="true">▶</span>{{ busy ? '正在获取游戏入口…' : launchFailed ? '重试游玩' : '开始游玩' }}
        </button>
      </div>
    </figure>
    <template v-else>
      <div class="player-toolbar">
        <button type="button" class="outline-button" :disabled="busy" @click="close">退出游戏</button>
        <button type="button" class="outline-button" :disabled="busy" @click="launch({ reload: true })">
          {{ busy ? '正在刷新…' : '重新加载' }}
        </button>
        <button type="button" class="outline-button" @click="fullscreen">切换全屏</button>
      </div>
      <iframe ref="frame" class="game-frame" :src="entry" :title="game.title"
        sandbox="allow-scripts allow-same-origin allow-pointer-lock" referrerpolicy="no-referrer"></iframe>
    </template>
    <p v-if="error" class="interaction-error" role="alert">{{ error }}</p>
  </div>
</template>
