import { createApp } from 'vue'
import App from './App.vue'
import Discover from './Discover.vue'
import './style.css'
import './discover.css'

const authRoutes = ['/login', '/register', '/create', '/profile', '/works']
createApp(authRoutes.includes(location.pathname) ? App : Discover).mount('#app')
