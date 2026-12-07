import { createApp } from 'vue'

if (/^\/games\/[a-z0-9]+(?:-[a-z0-9]+)*\/?$/.test(location.pathname)) {
  void Promise.all([import('../style.css'), import('../Discover.vue')]).then(([, { default: Discover }]) => {
    createApp(Discover).mount('#app')
  })
} else {
  void import('./Workspace.vue').then(({ default: Workspace }) => createApp(Workspace).mount('#app'))
}
