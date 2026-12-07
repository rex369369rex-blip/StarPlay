<script setup>
import Icon from './Icon.vue'

defineProps({ page: String, user: Object, loginUrl: String })
const links = [
  { label: '主页', path: '/', page: 'home', icon: 'home' },
  { label: '搜索', path: '/search', page: 'search', icon: 'search' },
  { label: '创作', path: '/create', page: 'create', icon: 'create' },
  { label: '个人主页', path: '/profile', page: 'profile', icon: 'user' },
]
</script>

<template>
  <aside class="workspace-sidebar" :class="{ compact: page === 'search' }">
    <template v-if="page === 'create'">
      <a class="back-home" href="/"><Icon name="back" />返回主页</a>
      <div class="sidebar-play" aria-current="page"><Icon name="create" /><span>创作</span></div>
      <nav class="sidebar-links" aria-label="创作导航">
        <button type="button" disabled><Icon name="plug" /><span>MCP</span><small>NEW</small></button>
        <hr />
        <button type="button" disabled><Icon name="earn" /><span>收益</span></button>
        <button type="button" disabled><Icon name="book" /><span>创作者学院</span></button>
        <button type="button" disabled><Icon name="more" /><span>更多</span></button>
      </nav>
    </template>
    <template v-else>
      <a class="sidebar-brand" href="/" aria-label="星游工坊首页"><Icon name="star" /><strong>星游工坊</strong></a>
      <a class="sidebar-play" href="/feed" aria-label="游玩"><Icon name="play" /><span>游玩</span></a>
      <nav class="sidebar-links" aria-label="主导航">
        <a v-for="link in links" :key="link.page" :href="link.path" :aria-label="link.label"
          :aria-current="page === link.page ? 'page' : undefined">
          <Icon :name="link.icon" /><span>{{ link.label }}</span>
        </a>
        <a v-if="!user" :href="loginUrl" aria-label="登录"><Icon name="login" /><span>登录</span></a>
        <button type="button" disabled aria-label="下载 App"><Icon name="download" /><span>下载 App</span></button>
        <details class="sidebar-menu">
          <summary aria-label="更多"><Icon name="more" /><span>更多</span></summary>
          <div><a href="/search?all=games">所有游戏</a><a href="/profile">账号</a></div>
        </details>
      </nav>
    </template>
  </aside>
</template>
