<script setup>
import { computed, onMounted, ref } from 'vue'
import { currentUser } from './auth'
import { gameRequest, submitInteraction } from './games'
import './discover.css'

const route = location.pathname.match(/^\/games\/([a-z0-9]+(?:-[a-z0-9]+)*)\/?$/)
const slug = route?.[1]
const atHome = location.pathname === '/'
const gamePath = slug ? `games/${slug}` : 'games'
const loginUrl = '/login?' + new URLSearchParams({ next: slug ? '/games/' + slug : '/' })
const user = ref(null)
const games = ref([])
const game = ref(null)
const loading = ref(true)
const pageError = ref('')
const search = ref('')
const tag = ref('')
const likes = ref({})
const comments = ref([])
const nextBefore = ref(null)
const loadingComments = ref(false)
const commentsError = ref('')
const draft = ref('')
const commentOperation = ref(null)
const commentBusy = ref(false)
const commentError = ref('')
const dateFormat = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium' })
const tags = computed(() => [...new Set(games.value.flatMap(item => item.tags))])
const visibleGames = computed(() => {
  const query = search.value.trim().toLocaleLowerCase()
  return games.value.filter(item => (!tag.value || item.tags.includes(tag.value)) &&
    [item.title, item.author, item.description, ...item.tags].some(value => value.toLocaleLowerCase().includes(query)))
})

async function load() {
  loading.value = true
  pageError.value = ''
  try {
    if (!slug && !atHome) throw new Error('该页面不存在。')
    user.value = await currentUser().catch(() => null)
    const data = await gameRequest(gamePath, { authenticated: Boolean(user.value) })
    if (slug) {
      game.value = data
      document.title = `${data.title} · 星游工坊`
      await loadComments()
    } else {
      games.value = data
    }
  } catch (error) {
    pageError.value = error.message
  } finally {
    loading.value = false
  }
}

async function loadComments(more = false) {
  loadingComments.value = true
  commentsError.value = ''
  try {
    const query = more ? '?before=' + encodeURIComponent(nextBefore.value) : ''
    const data = await gameRequest(`${gamePath}/comments${query}`)
    comments.value = more ? [...comments.value, ...data.items] : data.items
    nextBefore.value = data.next_before
  } catch (error) {
    commentsError.value = error.message
  } finally {
    loadingComments.value = false
  }
}

async function toggleLike(item) {
  if (!user.value) {
    location.assign(loginUrl)
    return
  }
  const key = item.slug
  const previous = likes.value[key]
  const body = previous?.body ?? { id: crypto.randomUUID(), liked: !item.liked }
  likes.value[key] = { busy: true, body }
  try {
    await submitInteraction(`games/${key}/like`, 'PUT', body)
    const latest = await gameRequest(`games/${key}`, { authenticated: true })
    Object.assign(item, { liked: latest.liked, like_count: latest.like_count })
    delete likes.value[key]
  } catch (error) {
    likes.value[key] = { error: error.message, body: error.terminal ? null : body }
  }
}

async function sendComment() {
  if (!draft.value.trim() || commentBusy.value) return
  commentBusy.value = true
  commentError.value = ''
  const body = commentOperation.value ?? { id: crypto.randomUUID(), content: draft.value.trim() }
  commentOperation.value = body
  try {
    await submitInteraction(`${gamePath}/comments`, 'POST', body)
    draft.value = ''
    commentOperation.value = null
    await loadComments()
  } catch (error) {
    if (error.terminal) commentOperation.value = null
    commentError.value = error.message
  } finally {
    commentBusy.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="discover">
    <header class="discover-topbar">
      <a class="brand" href="/" aria-label="星游工坊首页">
        <span class="brand-mark" aria-hidden="true"></span>
        <span>星游工坊</span>
      </a>
      <nav class="discover-nav" aria-label="主导航">
        <a href="/" :aria-current="atHome ? 'page' : undefined">首页</a>
        <a href="/create">创作工坊</a>
      </nav>
      <label v-if="atHome" class="search-field">
        <span class="search-icon" aria-hidden="true"></span>
        <input v-model="search" class="game-search" type="search" aria-label="搜索游戏、作者或标签"
          placeholder="搜索游戏、作者或标签" />
      </label>
      <div class="discover-actions">
        <a v-if="user" class="account-link" href="/create" aria-label="前往账号">我的账号</a>
        <a v-else class="primary-action" :href="loginUrl">登录</a>
      </div>
    </header>

    <main v-if="atHome" class="discover-content">
      <section class="discover-hero" aria-labelledby="discover-title">
        <div class="hero-copy">
          <h1 id="discover-title">在这里，发现有趣的游戏</h1>
          <p>探索星游工坊社区发布的网页游戏</p>
        </div>
      </section>
      <section id="games" class="games-shelf" aria-label="游戏列表">
        <div v-if="tags.length" class="tag-filters" role="group" aria-label="按标签筛选">
          <button type="button" :aria-pressed="!tag" @click="tag = ''">全部</button>
          <button v-for="name in tags" :key="name" type="button" :aria-pressed="tag === name"
            @click="tag = name">{{ name }}</button>
        </div>
        <p v-if="loading" class="page-state" role="status">正在加载作品…</p>
        <div v-else-if="pageError" class="page-state">
          <p role="alert">{{ pageError }}</p>
          <button class="outline-button" type="button" @click="load">重新加载</button>
        </div>
        <p v-else-if="!visibleGames.length" class="page-state" role="status">暂无符合条件的作品。</p>
        <div v-else class="game-grid">
          <article v-for="item in visibleGames" :key="item.slug" class="game-card">
            <a class="game-card-cover" :href="`/games/${item.slug}`" :aria-label="item.title" tabindex="-1">
              <img :src="item.cover_url" alt="" width="800" height="450" />
            </a>
            <div class="game-card-body">
              <div class="game-card-meta">
                <span class="author-avatar" aria-hidden="true">{{ [...item.author.trim()][0] }}</span>
                <span class="author">{{ item.author }}</span>
                <ul class="game-tags" aria-label="标签"><li v-for="name in item.tags" :key="name">{{ name }}</li></ul>
              </div>
              <h2><a :href="`/games/${item.slug}`">{{ item.title }}</a></h2>
              <p class="game-snippet">{{ item.description }}</p>
              <footer class="game-card-footer">
                <button type="button" class="like-button" :disabled="likes[item.slug]?.busy"
                  :aria-pressed="item.liked" :aria-label="`${item.liked ? '取消点赞' : '点赞'} ${item.title}`"
                  @click="toggleLike(item)">
                  <span aria-hidden="true">{{ item.liked ? '♥' : '♡' }}</span> {{ item.like_count }}
                </button>
                <time v-if="item.published_at" :datetime="item.published_at">{{ dateFormat.format(new Date(item.published_at)) }}</time>
              </footer>
              <p v-if="likes[item.slug]?.error" class="interaction-error" role="alert">{{ likes[item.slug].error }}</p>
            </div>
          </article>
        </div>
      </section>
    </main>

    <main v-else class="discover-content detail-content">
      <a href="/" class="back-link">← 返回首页</a>
      <p v-if="loading" class="page-state" role="status">正在加载作品…</p>
      <div v-else-if="pageError" class="page-state">
        <p role="alert">{{ pageError }}</p>
        <button v-if="slug" class="outline-button" type="button" @click="load">重新加载</button>
      </div>
      <template v-else-if="game">
        <section aria-labelledby="game-title">
          <header class="game-detail-header">
            <div>
              <h1 id="game-title">{{ game.title }}</h1>
              <p class="detail-byline">
                <span>{{ game.author }}</span>
                <time v-if="game.published_at" :datetime="game.published_at">{{ dateFormat.format(new Date(game.published_at)) }}发布</time>
              </p>
            </div>
            <ul class="game-tags" aria-label="标签"><li v-for="name in game.tags" :key="name">{{ name }}</li></ul>
            <button type="button" class="like-button detail-like" :disabled="likes[game.slug]?.busy"
              :aria-pressed="game.liked" :aria-label="game.liked ? '取消点赞' : '点赞'" @click="toggleLike(game)">
              <span aria-hidden="true">{{ game.liked ? '♥' : '♡' }}</span> {{ game.like_count }}
            </button>
          </header>
          <p v-if="likes[game.slug]?.error" class="interaction-error" role="alert">{{ likes[game.slug].error }}</p>
          <figure class="game-preview">
            <img :src="game.cover_url" :alt="game.title + '封面'" width="800" height="450" />
            <figcaption>暂未开放游玩</figcaption>
          </figure>
          <p class="detail-description">{{ game.description }}</p>
        </section>
        <section class="comment-section" aria-labelledby="comment-title">
          <h2 id="comment-title">评论</h2>
          <form v-if="user" class="comment-form" @submit.prevent="sendComment">
            <label for="comment-body">发表你的看法</label>
            <textarea id="comment-body" v-model="draft" rows="3" maxlength="500" required
              :disabled="commentBusy" @input="commentOperation = null; commentError = ''"></textarea>
            <div class="comment-actions">
              <span>{{ draft.length }} / 500</span>
              <button type="submit" class="primary-action" :disabled="commentBusy || !draft.trim()">
                {{ commentBusy ? '正在处理…' : commentOperation ? '重试提交' : '发表评论' }}
              </button>
            </div>
            <p v-if="commentError" class="interaction-error" role="alert">{{ commentError }}</p>
          </form>
          <p v-else class="comment-sign-in"><a :href="loginUrl">登录</a>后参与评论。</p>
          <p v-if="commentsError" class="interaction-error" role="alert">{{ commentsError }}</p>
          <button v-if="commentsError" class="outline-button" type="button" @click="loadComments()">刷新评论</button>
          <p v-if="loadingComments" class="comment-empty" role="status">正在加载评论…</p>
          <p v-if="!comments.length && !loadingComments && !commentsError" class="comment-empty">还没有评论。</p>
          <ol v-if="comments.length" class="comment-list">
            <li v-for="comment in comments" :key="comment.id">
              <div class="comment-meta">
                <strong>{{ comment.author }}</strong>
                <time :datetime="comment.created_at">{{ dateFormat.format(new Date(comment.created_at)) }}</time>
              </div>
              <p>{{ comment.content }}</p>
            </li>
          </ol>
          <button v-if="nextBefore" class="outline-button" type="button" :disabled="loadingComments"
            @click="loadComments(true)">加载更早的评论</button>
        </section>
      </template>
    </main>
  </div>
</template>
