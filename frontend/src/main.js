import { createApp } from 'vue'
import App from './App.vue'
import Discover from './Discover.vue'
import './style.css'

const authRoutes = ['/login', '/register', '/create']
createApp(authRoutes.includes(location.pathname) ? App : Discover).mount('#app')
