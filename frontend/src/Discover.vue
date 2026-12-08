<script setup>
import { computed, onMounted, ref } from 'vue'
import { currentUser } from './auth'
import { gameRequest, submitInteraction } from './games'
import SiteHeader from './SiteHeader.vue'
import GamePlayer from './GamePlayer.vue'

const route = location.pathname.match(/^\/games\/([a-z0-9]+(?:-[a-z0-9]+)*)\/?$/)
const slug = route?.[1]
const atHome = ['/', '/search'].includes(location.pathname)
const atRanking = location.pathname === '/ranking'
const atFavorites = location.pathname === '/favorites'
const atCatalog = atHome || atRanking || atFavorites
const gamePath = slug ? `games/${slug}` : 'games'
const loginUrl = '/login?' + new URLSearchParams({ next: slug ? '/games/' + slug : atCatalog ? location.pathname : '/' })
const pageSize = 20
const user = ref(null)
const games = ref([])
const game = ref(null)
const loading = ref(true)
const pageError = ref('')
const search = ref(new URLSearchParams(location.search).get('q') || '')
const tag = ref('')
const likes = ref({})
const favorites = ref({})
const favoriteListBusy = computed(() => atFavorites && Object.values(favorites.value).some(item => item.busy))
const nextPage = ref(null)
const pageMoreBusy = ref(false)
const pageMoreError = ref('')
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
  if (!atHome) return games.value
  const query = search.value.trim().toLocaleLowerCase()
  return games.value.filter(item => (!tag.value || item.tags.includes(tag.value)) &&
    [item.title, item.author, item.description, ...item.tags].some(value => value.toLocaleLowerCase().includes(query)))
})

async function loadCatalogPage(path, append = false) {
  const data = await gameRequest(path, { authenticated: Boolean(user.value) })
  const items = atRanking ? data.items : data
  games.value = append ? [...games.value, ...items.filter(item => !games.value.some(game => game.slug === item.slug))] : items
  nextPage.value = null
  if (atRanking && data.has_more) {
    const query = data.source === 'rolling' ? { as_of: data.as_of, offset: data.next_offset } : data.next_cursor
    nextPage.value = 'feed/hot?' + new URLSearchParams(query)
  } else if (atFavorites && items.length === pageSize) {
    const offset = Number(new URL(path, location.origin).searchParams.get('offset')) + pageSize
    nextPage.value = `me/favorites?limit=${pageSize}&offset=${offset}`
  }
}

async function loadMore() {
  pageMoreBusy.value = true
  pageMoreError.value = ''
  try {
    await loadCatalogPage(nextPage.value, true)
  } catch (error) {
    if (error.status === 410 && atRanking) await load()
    else pageMoreError.value = error.message
  } finally {
    pageMoreBusy.value = false
  }
}

async function load() {
  loading.value = true
  pageError.value = ''
  try {
    if (!slug && !atCatalog) throw new Error('该页面不存在。')
    user.value = await currentUser().catch(() => null)
    if (atFavorites && !user.value) {
      location.replace(loginUrl)
      return
    }
    if (slug) {
      const data = await gameRequest(gamePath, { authenticated: Boolean(user.value) })
      game.value = data
      document.title = `${data.title} · 星游工坊`
      void loadComments()
    } else {
      if (!atHome) document.title = (atRanking ? '游戏热榜' : '我的收藏') + ' · 星游工坊'
      await loadCatalogPage(atRanking ? 'feed/hot' : atFavorites ? `me/favorites?limit=${pageSize}` : gamePath)
    }
  } catch (error) {
    pageError.value = error.message
  } finally {
    loading.value = false
  }
}

async function toggleFavorite(item) {
  if (atFavorites && pageMoreBusy.value) return
  if (!user.value) {
    location.assign(loginUrl)
    return
  }
  favorites.value[item.slug] = { busy: true }
  try {
    const { favorited } = await gameRequest(`games/${item.slug}/favorite`, {
      authenticated: true, method: 'PUT', body: { favorited: !item.favorited },
    })
    item.favorited = favorited
    if (atFavorites && !favorited) {
      games.value = games.value.filter(game => game.slug !== item.slug)
      if (nextPage.value) {
        const offset = Number(new URL(nextPage.value, location.origin).searchParams.get('offset')) - 1
        nextPage.value = `me/favorites?limit=${pageSize}&offset=${offset}`
      }
    }
  } catch (error) {
    favorites.value[item.slug] = { error: error.message }
  } finally {
    favorites.value[item.slug].busy = false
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

if (atHome) document.title = '星游工坊 · 发现游戏'
onMounted(load)
</script>

<template>
  <div class="discover">
    <SiteHeader v-model:search="search" :active="atHome ? 'home' : atRanking ? 'ranking' : atFavorites ? 'favorites' : ''"
      :user="user" :login-url="loginUrl" />

    <main v-if="atCatalog" class="discover-content">
      <section v-if="atHome" class="discover-hero" aria-labelledby="discover-title">
        <div class="hero-copy">
          <h1 id="discover-title">在这里，发现有趣的游戏</h1>
          <p>免登录畅玩社区 AI 生成的网页游戏</p>
        </div>
      </section>
      <header v-else class="catalog-title">
        <h1>{{ atRanking ? '游戏热榜' : '我的收藏' }}</h1>
      </header>
      <section id="games" class="games-shelf" aria-label="游戏列表">
        <div v-if="atHome && tags.length" class="tag-filters" role="group" aria-label="按标签筛选">
          <button type="button" :aria-pressed="!tag" @click="tag = ''">全部</button>
          <button v-for="name in tags" :key="name" type="button" :aria-pressed="tag === name"
            @click="tag = name">{{ name }}</button>
        </div>
        <p v-if="loading" class="page-state" role="status">正在加载作品…</p>
        <div v-else-if="pageError" class="page-state">
          <p role="alert">{{ pageError }}</p>
          <button class="outline-button" type="button" @click="load">重新加载</button>
        </div>
        <p v-else-if="!visibleGames.length" class="page-state" role="status">
          {{ atFavorites ? '还没有收藏的游戏。' : '暂无符合条件的作品。' }}
        </p>
        <div v-else class="game-grid">
          <article v-for="item in visibleGames" :key="item.slug" class="game-card">
            <a class="game-card-cover" :href="`/games/${item.slug}`" :aria-label="item.title" tabindex="-1">
              <img :src="item.cover_url" alt="" width="800" height="450" />
            </a>
            <div class="game-card-body">
              <div class="game-card-meta">
                <span class="author-avatar" aria-hidden="true">{{ [...item.author.trim()][0] }}</span>
                <span class="author">{{ item.author }}</span>
                <span v-if="item.version" class="version-label">v{{ item.version }}</span>
                <ul class="game-tags" aria-label="标签"><li v-for="name in item.tags" :key="name">{{ name }}</li></ul>
              </div>
              <div class="game-card-title">
                <h2><a :href="`/games/${item.slug}`">{{ item.title }}</a></h2>
                <time v-if="item.published_at" :datetime="item.published_at">
                  {{ dateFormat.format(new Date(item.published_at)) }} 发布
                </time>
              </div>
              <footer class="game-card-footer">
                <div class="game-card-actions">
                  <button type="button" class="like-button" :disabled="likes[item.slug]?.busy"
                    :aria-pressed="item.liked" :aria-label="`${item.liked ? '取消点赞' : '点赞'} ${item.title}（${item.like_count}）`"
                    @click="toggleLike(item)">
                    <span aria-hidden="true">{{ item.liked ? '♥' : '♡' }}</span> {{ item.like_count }}
                  </button>
                  <button type="button" class="favorite-button" :disabled="favorites[item.slug]?.busy || (atFavorites && pageMoreBusy)"
                    :aria-pressed="item.favorited" :aria-label="`${item.favorited ? '取消收藏' : '收藏'} ${item.title}`"
                    @click="toggleFavorite(item)">
                    <span aria-hidden="true">{{ item.favorited ? '★' : '☆' }}</span>
                  </button>
                </div>
                <span v-if="atRanking">{{ item.heat_score }} 热度</span>
              </footer>
              <p v-if="likes[item.slug]?.error" class="interaction-error" role="alert">{{ likes[item.slug].error }}</p>
              <p v-if="favorites[item.slug]?.error" class="interaction-error" role="alert">{{ favorites[item.slug].error }}</p>
            </div>
          </article>
        </div>
        <p v-if="pageMoreError" class="interaction-error" role="alert">{{ pageMoreError }}</p>
        <button v-if="!loading && !pageError && nextPage" class="outline-button load-more" type="button"
          :disabled="pageMoreBusy || favoriteListBusy" @click="loadMore">{{ pageMoreBusy ? '正在加载…' : '加载更多' }}</button>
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
                <span v-if="game.version" class="version-label">v{{ game.version }}</span>
                <time v-if="game.published_at" :datetime="game.published_at">{{ dateFormat.format(new Date(game.published_at)) }}发布</time>
                <span>{{ game.play_count }} 次游玩</span>
              </p>
            </div>
            <ul class="game-tags" aria-label="标签"><li v-for="name in game.tags" :key="name">{{ name }}</li></ul>
            <button type="button" class="like-button detail-like" :disabled="likes[game.slug]?.busy"
              :aria-pressed="game.liked" :aria-label="game.liked ? '取消点赞' : '点赞'" @click="toggleLike(game)">
              <span aria-hidden="true">{{ game.liked ? '♥' : '♡' }}</span> {{ game.like_count }}
            </button>
            <button type="button" class="outline-button" :disabled="favorites[game.slug]?.busy"
              :aria-pressed="game.favorited" @click="toggleFavorite(game)">
              {{ game.favorited ? '★ 已收藏' : '☆ 收藏' }}
            </button>
          </header>
          <p v-if="likes[game.slug]?.error" class="interaction-error" role="alert">{{ likes[game.slug].error }}</p>
          <p v-if="favorites[game.slug]?.error" class="interaction-error" role="alert">{{ favorites[game.slug].error }}</p>
          <GamePlayer :game="game" @played="game.play_count = Math.max(game.play_count, $event)" />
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
