<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { currentUser, logout } from '../auth'
import { gameRequest, listFavorites, listGames, listHotGames } from '../games'
import AuthDialog from './AuthDialog.vue'
import Feed from './Feed.vue'
import GameTile from './GameTile.vue'
import Icon from './Icon.vue'
import Sidebar from './Sidebar.vue'
import './workspace.css'

const path = location.pathname.replace(/\/$/, '') || '/'
const query = new URLSearchParams(location.search)
const authMode = path === '/login' || path === '/register' ? path.slice(1) : ''
const page = ({ '/': 'home', '/search': 'search', '/profile': 'profile', '/create': 'create', '/feed': 'feed' })[path] ||
  (authMode ? 'home' : 'missing')
const author = page === 'profile' ? query.get('author') : null
const requested = query.get('next') || ''
const safeReturn = /^\/(?:search(?:\?all=(?:games|hot))?|profile(?:\?tab=favorites)?|create|feed(?:\?game=[a-z0-9]+(?:-[a-z0-9]+)*)?|games\/[a-z0-9]+(?:-[a-z0-9]+)*)?$/
const next = safeReturn.test(requested) ? requested : ''
const loginUrl = '/login?' + new URLSearchParams({ next: safeReturn.test(path + location.search) ? path + location.search : path })
const oauthErrors = {
  unavailable: 'Google 登录尚未配置。',
  expired: '这次 Google 登录已失效，请重新开始。',
  cancelled: 'Google 登录已取消。',
  failed: '暂时无法验证 Google 账号，请稍后重试。',
  email_in_use: '此邮箱已有账号，请使用原来的方式登录。',
}
const authError = oauthErrors[query.get('oauth')] || ''
const games = ref([])
const hotGames = ref([])
const hotError = ref('')
const user = ref(null)
const checking = ref(true)
const accountError = ref('')
const loading = ref(page !== 'create' && page !== 'missing')
const catalogError = ref('')
const search = ref('')
const tag = ref('')
const results = ref([])
const resultsLoading = ref(false)
const resultsError = ref('')
const moreResults = ref(false)
const hotPage = ref(null)
const favorites = ref([])
const favoritesLoading = ref(false)
const favoritesError = ref('')
const moreFavorites = ref(false)
const limit = 20
let searchVersion = 0
const sort = ref('popular')
const signingOut = ref(false)
const idea = ref('')
const ideaIndex = ref(0)
const allResults = query.get('all') === 'games'
const hotResults = query.get('all') === 'hot'
const showFavorites = page === 'profile' && !author && query.get('tab') === 'favorites'
const inspirations = [
  '驾驶能切换轨道的列车，在漂浮岛之间寻找失落的星图。',
  '在午夜图书馆调查会移动的书架，赶在天亮前解开谜题。',
  '操控一艘小飞船，在不断变化的陨石带中完成送货任务。',
]

const popular = computed(() => [...games.value].sort((a, b) => b.like_count - a.like_count))
const shelves = computed(() => [
  { title: '为你推荐', items: games.value, href: '/search?all=games' },
  { title: '发现更多', items: [...games.value].reverse(), href: '/search?all=games' },
  { title: '热榜', items: hotGames.value, href: '/search?all=hot', error: hotError.value },
])
const tags = computed(() => [...new Set(games.value.flatMap(game => game.tags))])
const showResults = computed(() => hotResults || allResults || Boolean(search.value.trim()) || Boolean(tag.value))
const profileName = computed(() => author || user.value?.email || '')
const profileGames = computed(() => {
  const source = sort.value === 'popular' ? popular.value : games.value
  return source.filter(game => game.author === profileName.value)
})
function closeSearch() { location.assign('/') }

async function loadGames() {
  loading.value = true
  catalogError.value = ''
  try {
    games.value = await gameRequest('games', { authenticated: Boolean(user.value) })
  } catch (failure) {
    catalogError.value = failure.message
  } finally {
    loading.value = false
  }
}

async function loadHotShelf() {
  hotError.value = ''
  try {
    const data = await listHotGames({ limit }, Boolean(user.value))
    hotGames.value = data.items
  } catch (error) {
    hotError.value = error.message
  }
}

async function loadSearch(append = false) {
  const version = ++searchVersion
  resultsLoading.value = true
  resultsError.value = ''
  if (!append) {
    moreResults.value = false
    hotPage.value = null
    results.value = []
  }
  try {
    let items
    if (hotResults) {
      const previous = hotPage.value
      const cursor = previous?.as_of ? { as_of: previous.as_of, offset: previous.next_offset } : previous?.next_cursor
      const data = await listHotGames({ limit, ...cursor }, Boolean(user.value))
      if (version !== searchVersion) return
      hotPage.value = data
      moreResults.value = data.has_more
      items = data.items
    } else {
      const params = { limit, offset: append ? results.value.length : 0 }
      if (search.value.trim()) params.q = search.value.trim()
      if (tag.value) params.tag = tag.value
      items = await listGames(params, Boolean(user.value))
      if (version !== searchVersion) return
      moreResults.value = items.length === limit
    }
    results.value = append ? [...results.value, ...items] : items
  } catch (error) {
    if (version === searchVersion) {
      resultsError.value = error.message
      if (hotResults && error.status === 410) moreResults.value = false
    }
  } finally {
    if (version === searchVersion) resultsLoading.value = false
  }
}

watch([search, tag, checking], (_, __, onCleanup) => {
  if (page !== 'search' || checking.value) return
  searchVersion += 1
  resultsLoading.value = showResults.value
  if (!showResults.value) return
  const timer = window.setTimeout(() => void loadSearch(), hotResults ? 0 : 200)
  onCleanup(() => window.clearTimeout(timer))
})

async function loadFavorites(append = false) {
  favoritesLoading.value = true
  favoritesError.value = ''
  try {
    const items = await listFavorites(limit, append ? favorites.value.length : 0)
    favorites.value = append ? [...favorites.value, ...items] : items
    moreFavorites.value = items.length === limit
  } catch (error) {
    favoritesError.value = error.message
  } finally {
    favoritesLoading.value = false
  }
}

onMounted(async () => {
  try {
    user.value = await currentUser()
  } catch (failure) {
    if (failure.status !== 401) accountError.value = failure.message
  } finally {
    checking.value = false
  }
  if (authMode && user.value) {
    location.replace(next || '/create')
    return
  }
  if (!user.value && !accountError.value && (page === 'create' || (page === 'profile' && !author))) {
    location.replace(loginUrl)
    return
  }
  if (page === 'home' || page === 'search') void loadHotShelf()
  if (showFavorites && user.value) await loadFavorites()
  if (loading.value && !showFavorites) await loadGames()
})

async function signOut() {
  signingOut.value = true
  accountError.value = ''
  try {
    await logout()
    location.replace('/login')
  } catch (failure) {
    accountError.value = failure.message
  } finally {
    signingOut.value = false
  }
}

async function shareProfile() {
  try {
    await navigator.clipboard.writeText(location.href)
    accountError.value = '主页链接已复制。'
  } catch {
    accountError.value = '无法复制链接，可从地址栏复制。'
  }
}

function inspire() {
  idea.value = inspirations[ideaIndex.value % inspirations.length]
  ideaIndex.value += 1
}

const titles = { home: '主页', search: '搜索', create: '创作', profile: '个人主页', feed: '游玩', missing: '页面不存在' }
document.title = (authMode === 'login' ? '登录' : authMode === 'register' ? '注册' : titles[page]) + ' · 星游工坊'
</script>

<template>
  <div class="reference-workspace" :class="'layout-' + page">
    <Sidebar :page="page" :user="user" :login-url="loginUrl" />
    <main v-if="page === 'home' || page === 'search'" class="catalog-page" :inert="page === 'search' || Boolean(authMode)">
      <h1 class="sr-only">发现游戏</h1>
      <p v-if="loading" class="data-state" role="status">正在加载作品…</p>
      <div v-else-if="catalogError" class="data-state">
        <p role="alert">{{ catalogError }}</p><button class="pill" type="button" @click="loadGames">重新加载</button>
      </div>
      <p v-else-if="!games.length" class="data-state">暂无已发布作品。</p>
      <section v-for="(shelf, index) in shelves" :key="shelf.title" class="catalog-shelf" :class="{ featured: index === 0 }">
        <header><h2>{{ shelf.title }}</h2><a :href="shelf.href">查看全部</a></header>
        <div v-if="shelf.error" class="data-state">
          <p role="alert">{{ shelf.error }}</p><button class="pill" type="button" @click="loadHotShelf">重试热榜</button>
        </div>
        <div v-else class="shelf-items">
          <GameTile v-for="(item, itemIndex) in shelf.items" :key="item.slug" :game="item"
            :eager="itemIndex < (index === 0 ? 8 : 11)" byline />
        </div>
      </section>
    </main>
    <template v-if="page === 'search'">
      <a class="search-shade" href="/" tabindex="-1" aria-hidden="true"></a>
      <aside class="search-drawer" aria-labelledby="search-title" @keydown.esc="closeSearch">
        <header><h1 id="search-title">{{ hotResults ? '热榜' : '搜索' }}</h1><a class="circle-button" href="/" aria-label="关闭搜索"><Icon name="close" /></a></header>
        <label v-if="!hotResults" class="search-input"><Icon name="search" />
          <input v-model="search" type="search" maxlength="100" aria-label="搜索游戏" placeholder="发现游戏" />
        </label>
        <div v-if="showResults" class="search-results">
          <div v-if="!hotResults && tags.length" class="tag-list" aria-label="按标签筛选">
            <button class="pill" type="button" :aria-pressed="!tag" @click="tag = ''">全部</button>
            <button v-for="label in tags" :key="label" class="pill" type="button" :aria-pressed="tag === label" @click="tag = label">
              {{ label }}
            </button>
          </div>
          <GameTile v-for="item in results" :key="item.slug" :game="item" byline :heat="hotResults" />
          <p v-if="resultsLoading || checking" role="status">正在加载作品…</p>
          <template v-else-if="resultsError">
            <p role="alert">{{ resultsError }}</p><button class="pill" type="button" @click="loadSearch()">重新加载</button>
          </template>
          <p v-else-if="!results.length" role="status">暂无符合条件的作品。</p>
          <button v-else-if="moreResults" class="pill" type="button" @click="loadSearch(true)">加载更多</button>
        </div>
      </aside>
    </template>

    <main v-if="page === 'create'" class="creation-page">
      <p v-if="checking" class="data-state" role="status">正在检查登录状态…</p>
      <p v-else-if="!user && accountError" class="data-state" role="alert">{{ accountError }}</p>
      <section v-else-if="user" class="creation-composer" aria-labelledby="creation-title">
        <Icon name="star" class="creation-star" />
        <h1 id="creation-title">你想创作什么游戏？</h1>
        <button class="pill primary inspire" type="button" @click="inspire">给我灵感</button>
        <div class="creation-divider"><span>或</span></div>
        <div class="creation-input">
          <textarea v-model="idea" placeholder="写下你的游戏构想…" aria-label="游戏构想"></textarea>
          <button class="circle-button" type="button" aria-label="游戏生成暂未开放" title="游戏生成暂未开放" disabled>
            <Icon name="send" />
          </button>
        </div>
      </section>
    </main>

    <main v-if="page === 'profile'" class="creator-page">
      <p v-if="checking && !author" class="data-state" role="status">正在检查登录状态…</p>
      <p v-else-if="!profileName && accountError" class="data-state" role="alert">{{ accountError }}</p>
      <template v-else-if="profileName">
        <section class="creator-profile" aria-labelledby="profile-title">
          <div class="creator-banner"></div>
          <div class="creator-info">
            <div class="creator-avatar" aria-hidden="true">{{ profileName.slice(0, 1).toUpperCase() }}</div>
            <div class="creator-description">
              <h1 id="profile-title">{{ author ? '@' : '' }}{{ profileName }}</h1>
              <p v-if="!showFavorites && !loading && !catalogError">{{ profileGames.length }} 款作品</p>
              <p v-if="accountError" role="status">{{ accountError }}</p>
            </div>
            <div class="creator-buttons">
              <button v-if="author" class="pill" type="button" @click="shareProfile"><Icon name="share" />分享主页</button>
              <button v-if="author" class="pill primary" type="button" disabled>＋ 关注</button>
              <button v-else class="pill primary" type="button" :disabled="signingOut" @click="signOut">退出登录</button>
            </div>
          </div>
        </section>
        <section class="creator-games">
          <header>
            <h2>{{ showFavorites ? '我的收藏' : '游戏' }}</h2>
            <a v-if="!author" class="pill" :href="showFavorites ? '/profile' : '/profile?tab=favorites'">
              {{ showFavorites ? '我的游戏' : '我的收藏' }}
            </a>
            <select v-if="!showFavorites" v-model="sort" aria-label="游戏排序">
              <option value="popular">热门</option><option value="newest">最新</option>
            </select>
          </header>
          <template v-if="showFavorites">
            <div v-if="favorites.length" class="creator-grid">
              <GameTile v-for="item in favorites" :key="item.slug" :game="item" count />
            </div>
            <p v-if="favoritesLoading" class="data-state" role="status">正在加载收藏…</p>
            <div v-else-if="favoritesError" class="data-state">
              <p role="alert">{{ favoritesError }}</p>
              <button class="pill" type="button" @click="loadFavorites(Boolean(favorites.length))">重新加载</button>
            </div>
            <p v-else-if="!favorites.length" class="data-state">暂无收藏。</p>
            <button v-else-if="moreFavorites" class="pill" type="button" @click="loadFavorites(true)">加载更多收藏</button>
          </template>
          <p v-else-if="loading" class="data-state" role="status">正在加载作品…</p>
          <div v-else-if="catalogError" class="data-state">
            <p role="alert">{{ catalogError }}</p><button class="pill" type="button" @click="loadGames">重新加载</button>
          </div>
          <p v-else-if="!profileGames.length" class="data-state">暂无已发布作品。</p>
          <div v-else class="creator-grid">
            <GameTile v-for="item in profileGames" :key="item.slug" :game="item" count />
          </div>
        </section>
      </template>
    </main>
    <template v-if="page === 'feed'">
      <p v-if="loading" class="data-state" role="status">正在加载作品…</p>
      <div v-else-if="catalogError" class="data-state">
        <p role="alert">{{ catalogError }}</p><button class="pill" type="button" @click="loadGames">重新加载</button>
      </div>
      <Feed v-else :games="games" :user="user" :login-url="loginUrl" />
    </template>
    <main v-if="page === 'missing'" class="data-state"><h1>该页面不存在。</h1><a href="/">返回主页</a></main>
    <AuthDialog v-if="authMode && !checking && !user" :mode="authMode" :next="next" :initial-error="authError || accountError" />
  </div>
</template>
