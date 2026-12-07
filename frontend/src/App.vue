<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { authProviders, currentUser, login, logout, register } from './auth'

const mode = ref(location.pathname === '/register' ? 'register' : 'login')
const isRegister = computed(() => mode.value === 'register')
const user = ref(null)
const email = ref('')
const password = ref('')
const showPassword = ref(false)
const checking = ref(true)
const busy = ref(false)
const error = ref('')
const notice = ref('')
const googleEnabled = ref(false)
const requestedPath = new URLSearchParams(location.search).get('next') || ''
const returnPath = /^\/(?:games\/[a-z0-9]+(?:-[a-z0-9]+)*)?$/.test(requestedPath) ? requestedPath : ''
const googleErrors = new Map([
  ['unavailable', 'Google 登录尚未配置。'],
  ['expired', '这次 Google 登录已失效，请重新开始。'],
  ['cancelled', 'Google 登录已取消。'],
  ['failed', '暂时无法验证 Google 账号，请稍后重试。'],
  ['email_in_use', '此邮箱已有账号，请使用原来的方式登录。'],
])

function navigate(path, replace = false) {
  if (location.pathname !== path) history[replace ? 'replaceState' : 'pushState'](null, '', path)
}

function selectMode(nextMode, replace = false) {
  mode.value = nextMode
  const path = `/${nextMode}${returnPath ? '?' + new URLSearchParams({ next: returnPath }) : ''}`
  if (location.pathname + location.search !== path) {
    history[replace ? 'replaceState' : 'pushState'](null, '', path)
  }
  password.value = ''
  showPassword.value = false
  error.value = ''
  notice.value = ''
}

async function restore() {
  checking.value = true
  error.value = ''
  try {
    user.value = await currentUser()
    if (returnPath) location.replace(returnPath)
    else navigate('/create', true)
  } catch (failure) {
    user.value = null
    if (failure.status !== 401) error.value = failure.message
    if (location.pathname === '/create') navigate('/login', true)
  } finally {
    checking.value = false
  }
}

function onPopState() {
  if (user.value || location.pathname === '/create') {
    void restore()
    return
  }
  selectMode(location.pathname === '/register' ? 'register' : 'login', true)
}

onMounted(() => {
  const googleError = googleErrors.get(new URLSearchParams(location.search).get('oauth'))
  if (googleError) history.replaceState(null, '', location.pathname)
  void restore().then(() => {
    if (googleError && !user.value && !error.value) error.value = googleError
  })
  void authProviders().then(({ google }) => { googleEnabled.value = google }).catch(() => {})
  window.addEventListener('popstate', onPopState)
})
onUnmounted(() => window.removeEventListener('popstate', onPopState))

async function submit() {
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    const credentials = { email: email.value.trim(), password: password.value }
    if (isRegister.value) {
      const account = await register(credentials)
      selectMode('login', true)
      email.value = account.email
      notice.value = '账号已创建。请使用刚设置的密码登录。'
    } else {
      user.value = await login(credentials)
      password.value = ''
      showPassword.value = false
      if (returnPath) location.replace(returnPath)
      else navigate('/create', true)
    }
  } catch (failure) {
    error.value = failure.message
  } finally {
    busy.value = false
  }
}

async function signOut() {
  busy.value = true
  error.value = ''
  try {
    await logout()
    user.value = null
    email.value = ''
    selectMode('login', true)
    notice.value = '已退出登录。'
  } catch (failure) {
    error.value = failure.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="shell">
    <header class="topbar">
      <a class="brand" href="/" aria-label="星游工坊发现页">
        <span class="brand-mark" aria-hidden="true">✦</span>
        <span>星游工坊<span class="brand-english">STARPLAY STUDIO</span></span>
      </a>
      <a v-if="user" class="top-link" href="/create" aria-current="page">创作空间</a>
      <span v-else class="top-label">创作者账号</span>
    </header>

    <main class="auth-layout">
      <figure class="artwork" aria-label="暮色下，一只背着行囊的猫眺望远处的城堡">
        <figcaption><span aria-hidden="true">✦</span> 想象你的下一个游戏世界</figcaption>
      </figure>

      <section class="auth-panel" :aria-labelledby="checking ? undefined : 'auth-title'">
        <div v-if="checking" class="panel-inner loading" role="status">正在检查登录状态…</div>
        <div v-else-if="user" class="panel-inner">
          <div class="account-icon" aria-hidden="true">✦</div>
          <h1 id="auth-title">创作空间</h1>
          <p class="intro">当前登录账号</p>
          <p class="account-email">{{ user.email }}</p>
          <p v-if="error" class="feedback error" role="alert">{{ error }}</p>
          <button class="primary" type="button" :disabled="busy" @click="signOut">
            {{ busy ? '正在退出…' : '退出登录' }}
          </button>
        </div>
        <div v-else class="panel-inner">
          <div class="mode-switch" aria-label="账号操作">
            <button type="button" :class="{ active: !isRegister }" :aria-pressed="!isRegister"
              :disabled="busy" @click="selectMode('login')">登录</button>
            <button type="button" :class="{ active: isRegister }" :aria-pressed="isRegister"
              :disabled="busy" @click="selectMode('register')">注册</button>
          </div>
          <h1 id="auth-title">{{ isRegister ? '创建你的账号' : '欢迎回到工坊' }}</h1>
          <p class="intro">{{ isRegister ? '使用邮箱注册，开启你的创作之旅。' : '使用邮箱登录，进入你的创作空间。' }}</p>

          <form @submit.prevent="submit">
            <label for="email">邮箱地址</label>
            <div class="field">
              <span class="field-icon mail" aria-hidden="true"></span>
              <input id="email" v-model="email" type="email" name="email" autocomplete="username"
                placeholder="you@example.com" maxlength="254" required :disabled="busy" />
            </div>
            <label for="password">密码</label>
            <div class="field">
              <span class="field-icon lock" aria-hidden="true"></span>
              <input id="password" v-model="password" :type="showPassword ? 'text' : 'password'"
                name="password" :autocomplete="isRegister ? 'new-password' : 'current-password'"
                :placeholder="isRegister ? '至少 8 个字符' : '输入密码'" :minlength="isRegister ? 8 : 1"
                maxlength="128" required :disabled="busy" />
              <button class="password-toggle" type="button" :aria-label="showPassword ? '隐藏密码' : '显示密码'"
                :aria-pressed="showPassword" @click="showPassword = !showPassword">
                <span class="eye" :class="{ hidden: !showPassword }" aria-hidden="true"></span>
              </button>
            </div>
            <p v-if="error" class="feedback error" role="alert">{{ error }}</p>
            <p v-if="notice" class="feedback notice" role="status">{{ notice }}</p>
            <button class="primary" type="submit" :disabled="busy">
              {{ busy ? '正在提交…' : isRegister ? '创建账号' : '登录' }} <span aria-hidden="true">→</span>
            </button>
          </form>
          <div v-if="googleEnabled" class="google-entry">
            <span class="method-divider">或</span>
            <a class="google-button" href="/api/auth/google/start">使用 Google 继续</a>
          </div>
        </div>
      </section>
    </main>
  </div>
</template>
