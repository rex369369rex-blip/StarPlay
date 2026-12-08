<script setup>
import { onMounted, ref } from 'vue'
import { fetchMyWorks } from './create'

const works = ref([])
const loading = ref(false)
const error = ref('')
const pageSize = 20
const hasMore = ref(true)

async function load() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    const page = await fetchMyWorks(pageSize, works.value.length)
    hasMore.value = page.length === pageSize
    works.value.push(...page)
  } catch (failure) {
    error.value = failure.message
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  document.title = '我的作品 · 星游工坊'
  void load()
})
</script>

<template>
  <main class="discover-content my-works" aria-labelledby="works-title">
    <div class="works-heading">
      <h1 id="works-title">我的作品</h1>
      <a class="primary-action" href="/create?new=1">新建创作</a>
    </div>
    <p v-if="error" class="page-state" role="alert">{{ error }}</p>
    <p v-else-if="!works.length && !loading" class="page-state">暂无作品。完成一次创作后，草稿会出现在这里。</p>
    <div v-if="works.length" class="game-grid">
      <article v-for="work in works" :key="work.slug" class="game-card">
        <a class="game-card-cover" :href="'/create?work=' + work.task_id" :aria-label="'继续创作 ' + work.title">
          <img :src="work.cover_url" alt="" loading="lazy" width="640" height="295">
        </a>
        <div class="game-card-body">
          <div class="game-card-meta">
            <span class="work-version">v{{ work.version }} · {{ work.status === 'draft' ? '草稿' : '已发布' }}</span>
            <span v-if="work.status === 'draft' && work.published_version" class="work-public-version">
              线上 v{{ work.published_version }}
            </span>
          </div>
          <div class="game-card-title"><h2>{{ work.title }}</h2></div>
          <p class="work-description">{{ work.description }}</p>
          <footer class="game-card-footer">
            <a class="primary-action" :href="'/create?work=' + work.task_id">继续创作</a>
            <a v-if="work.published_version" class="work-public-link" :href="'/games/' + work.slug">公开页面</a>
          </footer>
        </div>
      </article>
    </div>
    <p v-if="loading" class="page-state" role="status">正在加载作品…</p>
    <button v-else-if="error || (works.length && hasMore)" class="outline-button works-more" type="button" @click="load">
      {{ error ? '重新加载' : '加载更多' }}
    </button>
  </main>
</template>

<style scoped>
.my-works { padding-block: clamp(24px, 4vw, 58px); }
.works-heading { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; margin-bottom: 20px; }
.works-heading h1 { margin: 0; }
.work-version { color: var(--accent-hover); background: var(--accent-soft); padding: 3px 8px; border-radius: 6px; font-size: .85rem; }
.work-public-version, .work-description { color: var(--muted); }
.work-public-version { font-size: .8rem; }
.work-description { margin: 8px 0 13px; overflow-wrap: anywhere; }
.work-public-link { color: var(--accent-hover); }
.works-more { display: block; padding: 8px 15px; margin: 18px auto 0; }
</style>
