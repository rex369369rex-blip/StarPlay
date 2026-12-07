<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { gameRequest, submitInteraction } from '../games'
import Icon from './Icon.vue'

const props = defineProps({ games: Array, user: Object, loginUrl: String })
const selected = ref(new URLSearchParams(location.search).get('game'))
const pending = ref(false)
const message = ref('')
const attempts = new Map()
const index = computed(() => Math.max(0, props.games.findIndex(item => item.slug === selected.value)))
const game = computed(() => props.games[index.value])
const detailUrl = computed(() => game.value ? '/games/' + game.value.slug : '')
const authorUrl = computed(() => game.value ? '/profile?author=' + encodeURIComponent(game.value.author) : '')

function changeGame(step) {
  const next = props.games[index.value + step]
  if (!next) return
  selected.value = next.slug
  message.value = ''
  history.replaceState(null, '', '/feed?' + new URLSearchParams({ game: next.slug }))
}

function onKeyDown(event) {
  if (event.defaultPrevented || !['ArrowUp', 'ArrowDown'].includes(event.key)) return
  event.preventDefault()
  changeGame(event.key === 'ArrowUp' ? -1 : 1)
}

async function share() {
  try {
    await navigator.clipboard.writeText(location.origin + '/feed?' + new URLSearchParams({ game: game.value.slug }))
    message.value = '链接已复制。'
  } catch {
    message.value = '无法复制链接，可从地址栏复制。'
  }
}

async function like() {
  if (!props.user) {
    location.assign('/login?' + new URLSearchParams({ next: '/feed?' + new URLSearchParams({ game: game.value.slug }) }))
    return
  }
  if (pending.value) return
  const item = game.value
  const body = attempts.get(item.slug) ?? { id: crypto.randomUUID(), liked: !item.liked }
  pending.value = true
  message.value = ''
  attempts.set(item.slug, body)
  try {
    await submitInteraction(`games/${item.slug}/like`, 'PUT', body)
    const latest = await gameRequest(`games/${item.slug}`, { authenticated: true })
    Object.assign(item, { liked: latest.liked, like_count: latest.like_count })
    attempts.delete(item.slug)
  } catch (error) {
    if (error.terminal) attempts.delete(item.slug)
    if (game.value === item) message.value = error.message
  } finally {
    pending.value = false
  }
}

onMounted(() => window.addEventListener('keydown', onKeyDown))
onUnmounted(() => window.removeEventListener('keydown', onKeyDown))
</script>

<template>
  <main class="feed-page" aria-label="游戏 Feed">
    <div class="feed-account">
      <button class="pill" type="button" disabled><Icon name="download" />下载 App</button>
      <a v-if="!user" class="pill primary" :href="loginUrl">登录</a>
    </div>
    <p v-if="!game" class="data-state">暂无可显示的作品。</p>
    <template v-else>
      <article class="feed-stage" :aria-label="game.title">
        <img class="feed-backdrop" :src="game.cover_url" alt="" />
        <h1>{{ game.title }}</h1>
        <a class="feed-cover" :href="detailUrl" :aria-label="'查看作品 ' + game.title">
          <img :src="game.cover_url" alt="" />
          <span class="feed-start"><Icon name="play" /></span>
        </a>
        <div class="feed-creator">
          <a class="creator-avatar" :href="authorUrl" :aria-label="game.author">{{ game.author?.slice(0, 1) }}</a>
          <div><strong>{{ game.author }}</strong><a :href="authorUrl">浏览创作者的游戏</a></div>
        </div>
      </article>
      <div class="feed-actions">
        <button type="button" disabled><span><Icon name="trophy" /></span>排行榜</button>
        <button type="button" @click="share"><span><Icon name="share" /></span>分享</button>
        <a :href="detailUrl + '#comment-title'"><span><Icon name="comment" /></span>评论</a>
        <button type="button" :aria-pressed="Boolean(game.liked)" :disabled="pending" @click="like">
          <span><Icon name="heart" /></span>{{ game.like_count }}<small class="sr-only"> 次点赞</small>
        </button>
        <button type="button" disabled><span><Icon name="bookmark" /></span>收藏</button>
        <a :href="authorUrl" :aria-label="game.author"><span class="creator-avatar">{{ game.author?.slice(0, 1) }}</span></a>
      </div>
      <div class="feed-movement">
        <button class="circle-button" type="button" aria-label="上一个游戏" :disabled="index === 0" @click="changeGame(-1)"><Icon name="up" /></button>
        <button class="circle-button" type="button" aria-label="下一个游戏" :disabled="index === games.length - 1" @click="changeGame(1)"><Icon name="down" /></button>
      </div>
      <p v-if="message" class="feed-message" role="status">{{ message }}</p>
    </template>
  </main>
</template>
