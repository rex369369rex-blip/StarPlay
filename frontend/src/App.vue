<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { authProviders, currentUser, login, logout, register } from './auth'
import SiteHeader from './SiteHeader.vue'
import CreateWorkbench from './CreateWorkbench.vue'
import MyWorks from './MyWorks.vue'

const isProfile = location.pathname === '/profile'
const isWorks = location.pathname === '/works'
const memberDestination = isProfile ? '/profile' : isWorks ? '/works' : '/create'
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
const returnPath = /^\/(?:ranking|favorites|profile|works|search|create(?:\?work=[0-9a-f-]{36})?|games\/[a-z0-9]+(?:-[a-z0-9]+)*)?$/.test(requestedPath) ? requestedPath : ''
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
    else navigate(memberDestination, true)
  } catch (failure) {
    user.value = null
    if (failure.status !== 401) error.value = failure.message
    if (failure.status === 401 && (isProfile || isWorks || (location.pathname === '/create' && location.search))) {
      location.replace('/login?' + new URLSearchParams({ next: location.pathname + location.search }))
    } else if (location.pathname === '/create') navigate('/login', true)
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
      else navigate(memberDestination, true)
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
    if (isProfile) {
      location.replace('/login')
      return
    }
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
  <div v-if="user && !checking" class="member-layout">
    <CreateWorkbench v-if="!isProfile && !isWorks" :user="user" />
    <SiteHeader v-else :user="user" />
    <MyWorks v-if="isWorks" />
    <main v-if="isProfile" class="member-page discover-content">
      <section class="member-panel" aria-labelledby="member-title">
        <h1 id="member-title">我的账号</h1>
        <p class="intro">当前登录账号</p>
        <p class="account-email">{{ user.email }}</p>
        <p v-if="error" class="feedback error" role="alert">{{ error }}</p>
        <div class="member-actions">
          <a class="primary-action" href="/favorites">我的收藏</a>
          <a class="outline-button" href="/works">我的作品</a>
          <button class="outline-button" type="button" :disabled="busy" @click="signOut">
            {{ busy ? '正在退出…' : '退出登录' }}
          </button>
        </div>
      </section>
    </main>
  </div>
  <main v-else class="auth-layout">
    <section class="auth-panel" :aria-labelledby="checking ? undefined : 'auth-title'">
      <a class="brand auth-brand" href="/" aria-label="星游工坊首页">
        <span class="brand-mark" aria-hidden="true"></span>
        <span>星游工坊</span>
      </a>
      <div v-if="checking" class="panel-inner loading" role="status">正在检查登录状态…</div>
      <div v-else class="panel-inner">
        <h1 id="auth-title">{{ isRegister ? '创建你的账号' : '登录你的账号' }}</h1>
        <p class="intro">{{ isRegister ? '使用邮箱注册星游工坊账号' : '登录后即可进入创作工坊' }}</p>

        <form @submit.prevent="submit">
          <label for="email">邮箱</label>
          <div class="field">
            <input id="email" v-model="email" type="email" name="email" autocomplete="username"
              placeholder="you@example.com" maxlength="254" required :disabled="busy" />
          </div>
          <label for="password">密码</label>
          <div class="field">
            <input id="password" v-model="password" :type="showPassword ? 'text' : 'password'"
              name="password" :autocomplete="isRegister ? 'new-password' : 'current-password'"
              :placeholder="isRegister ? '至少 8 个字符' : '请输入密码'" :minlength="isRegister ? 8 : 1"
              maxlength="128" required :disabled="busy" />
            <button class="password-toggle" type="button" :aria-label="showPassword ? '隐藏密码' : '显示密码'"
              :aria-pressed="showPassword" :disabled="busy" @click="showPassword = !showPassword">
              <span class="eye" :class="{ hidden: !showPassword }" aria-hidden="true"></span>
            </button>
          </div>
          <p v-if="error" class="feedback error" role="alert">{{ error }}</p>
          <p v-if="notice" class="feedback notice" role="status">{{ notice }}</p>
          <button class="primary" type="submit" :disabled="busy">
            {{ busy ? '正在提交…' : isRegister ? '创建账号' : '登录' }}
          </button>
        </form>
        <p class="mode-switch">
          {{ isRegister ? '已有账号？' : '还没有账号？' }}
          <button type="button" :disabled="busy" @click="selectMode(isRegister ? 'login' : 'register')">
            {{ isRegister ? '返回登录' : '立即注册' }}
          </button>
        </p>
        <div v-if="googleEnabled" class="google-entry">
          <span class="method-divider">或使用以下方式</span>
          <a class="google-button" href="/api/auth/google/start">使用 Google 继续</a>
        </div>
      </div>
    </section>
  </main>
</template>
