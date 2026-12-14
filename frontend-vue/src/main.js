import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'

import App from './App.vue'
import router from './router'
import { registerIcons } from './plugins/icons'
import './styles/index.css'

const app = createApp(App)

// 只注册实际用到的图标（清单在 plugins/icons.js），避免整个图标包进主包
registerIcons(app)

app.use(createPinia())
app.use(router)
app.use(ElementPlus, { locale: zhCn })
app.mount('#app')
