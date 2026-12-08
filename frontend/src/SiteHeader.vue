<script setup>
const props = defineProps({
  active: { type: String, default: '' },
  user: { type: Object, default: null },
  loginUrl: { type: String, default: '/login' },
  search: { type: String, default: '' },
})

defineEmits(['update:search'])

function submitSearch(event) {
  if (props.active !== 'home') return
  event.preventDefault()
  document.getElementById('games')?.scrollIntoView()
}
</script>

<template>
  <header class="discover-topbar">
    <a class="brand" href="/" aria-label="星游工坊首页">
      <span class="brand-mark" aria-hidden="true"></span>
      <span>星游工坊</span>
    </a>
    <nav class="discover-nav" aria-label="主导航">
      <a href="/" :aria-current="active === 'home' ? 'page' : undefined">首页</a>
      <a href="/#games">发现</a>
      <a href="/ranking" :aria-current="active === 'ranking' ? 'page' : undefined">排行</a>
      <a href="/create" :aria-current="active === 'create' ? 'page' : undefined">创作工坊</a>
      <a :href="user ? '/favorites' : '/login?next=%2Ffavorites'"
        :aria-current="active === 'favorites' ? 'page' : undefined">我的收藏</a>
    </nav>
    <form class="search-field" action="/" role="search" @submit="submitSearch">
      <span class="search-icon search-leading" aria-hidden="true"></span>
      <input class="game-search" type="search" name="q" :value="search"
        aria-label="搜索游戏、作者或标签" placeholder="搜索游戏、作者或标签"
        @input="$emit('update:search', $event.target.value)" />
      <button class="search-submit" type="submit" aria-label="搜索">
        <span class="search-icon" aria-hidden="true"></span>
      </button>
    </form>
    <div class="discover-actions">
      <a v-if="user" class="account-link account-avatar" href="/profile" aria-label="我的账号">
        {{ user.email.slice(0, 1).toUpperCase() }}
      </a>
      <a v-else class="primary-action" :href="loginUrl">登录</a>
    </div>
  </header>
</template>
