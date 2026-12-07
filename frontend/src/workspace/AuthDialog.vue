<script setup>
import { computed, onMounted, ref } from 'vue'
import { authProviders, login, register } from '../auth'
import Icon from './Icon.vue'

const props = defineProps({ mode: String, next: String, initialError: String })
const panel = ref(null)
const stage = ref(props.mode === 'register' ? 'register' : props.initialError ? 'login' : 'intro')
const email = ref('')
const password = ref('')
const visible = ref(false)
const error = ref(props.initialError || '')
const notice = ref('')
const pending = ref(false)
const google = ref(false)
const registration = computed(() => stage.value === 'register')
const perks = ['获取个性化游戏推荐', '随时找到喜欢的游戏', '拥有专属个人主页', '创作自己的游戏']
const intro = computed(() => stage.value === 'intro')
const closeUrl = computed(() => props.next === '/create' || props.next?.startsWith('/profile') ? '/' : props.next || '/')

onMounted(() => {
  panel.value.showModal()
  void authProviders().then(({ google: enabled }) => { google.value = enabled }).catch(() => {})
})

function closeDialog() {
  location.replace(closeUrl.value)
}

function changeStage(value) {
  stage.value = value
  error.value = ''
  notice.value = ''
  password.value = ''
  visible.value = false
}

async function submit() {
  pending.value = true
  error.value = ''
  notice.value = ''
  try {
    const credentials = { email: email.value.trim(), password: password.value }
    if (registration.value) {
      const account = await register(credentials)
      changeStage('login')
      email.value = account.email
      notice.value = '账号已创建，请登录。'
    } else {
      await login(credentials)
      location.replace(props.next || '/create')
    }
  } catch (failure) {
    error.value = failure.message
  } finally {
    pending.value = false
  }
}
</script>

<template>
  <dialog ref="panel" class="account-dialog" aria-labelledby="account-title" @cancel.prevent="closeDialog">
    <a class="circle-button modal-close" :href="closeUrl" aria-label="关闭">
      <Icon name="close" />
    </a>
    <Icon name="star" class="account-star" />
    <h1 id="account-title">{{ intro ? '创建免费账号' : registration ? '创建账号' : '登录星游工坊' }}</h1>
    <template v-if="intro">
      <ul class="account-perks">
        <li v-for="(perk, index) in perks" :key="perk">
          <span aria-hidden="true">{{ ['🪐', '🌍', '☄️', '🌌'][index] }}</span>{{ perk }}
        </li>
      </ul>
      <button class="pill primary" type="button" @click="changeStage('register')">创建账号</button>
    </template>
    <form v-else class="account-form" @submit.prevent="submit">
      <label for="account-email">邮箱</label>
      <input id="account-email" v-model="email" type="email" autocomplete="username" required maxlength="254" :disabled="pending" />
      <label for="account-password">密码</label>
      <div class="password-field">
        <input id="account-password" v-model="password" :type="visible ? 'text' : 'password'"
          :autocomplete="registration ? 'new-password' : 'current-password'" required :minlength="registration ? 8 : 1"
          maxlength="128" :placeholder="registration ? '至少 8 个字符' : '输入密码'" :disabled="pending" />
        <button type="button" :aria-pressed="visible" @click="visible = !visible">{{ visible ? '隐藏' : '显示' }}</button>
      </div>
      <p v-if="error" class="form-message" role="alert">{{ error }}</p>
      <p v-if="notice" class="form-message" role="status">{{ notice }}</p>
      <button class="pill primary" type="submit" :disabled="pending">{{ pending ? '正在提交…' : registration ? '创建账号' : '登录' }}</button>
    </form>
    <a v-if="google" class="pill google-pill" href="/api/auth/google/start"><b aria-hidden="true">G</b> 使用 Google 继续</a>
    <button v-else-if="intro" class="pill google-pill" type="button" disabled title="Google 登录暂未配置">
      <b aria-hidden="true">G</b> 使用 Google 继续
    </button>
    <p class="account-switch">
      {{ stage === 'login' ? '还没有账号？' : '已有账号？' }}
      <button type="button" :disabled="pending" @click="changeStage(stage === 'login' ? 'register' : 'login')">
        {{ stage === 'login' ? '创建账号' : '登录' }}
      </button>
    </p>
  </dialog>
</template>
