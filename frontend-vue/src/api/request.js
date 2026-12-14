import axios from 'axios'
import { ElMessage } from 'element-plus'

const BASE = '/api/v1'
const ACCESS_KEY = 'lr_access_token'
const REFRESH_KEY = 'lr_refresh_token'
const USER_KEY = 'lr_user'

/** 令牌与当前用户的本地存储。集中一处，避免各页面各存一套。 */
export const tokenStore = {
  get access() {
    return localStorage.getItem(ACCESS_KEY) || ''
  },
  get refresh() {
    return localStorage.getItem(REFRESH_KEY) || ''
  },
  get user() {
    try {
      return JSON.parse(localStorage.getItem(USER_KEY) || 'null')
    } catch {
      return null
    }
  },
  /** 登录/刷新后写入，data 为后端 _issue_tokens 的结构 */
  saveLogin(data) {
    if (!data) return
    if (data.access_token) localStorage.setItem(ACCESS_KEY, data.access_token)
    if (data.refresh_token) localStorage.setItem(REFRESH_KEY, data.refresh_token)
    if (data.user) localStorage.setItem(USER_KEY, JSON.stringify(data.user))
  },
  saveTokens(data) {
    if (!data) return
    if (data.access_token) localStorage.setItem(ACCESS_KEY, data.access_token)
    if (data.refresh_token) localStorage.setItem(REFRESH_KEY, data.refresh_token)
  },
  clear() {
    localStorage.removeItem(ACCESS_KEY)
    localStorage.removeItem(REFRESH_KEY)
    localStorage.removeItem(USER_KEY)
  }
}

/** 从各种错误响应里抽一句人能看懂的话 */
function pickMessage(body, status) {
  if (!body) return `请求失败（${status}）`
  // FastAPI 原生校验错误
  if (Array.isArray(body.detail)) {
    const first = body.detail[0] || {}
    const field = Array.isArray(first.loc) ? first.loc.slice(1).join('.') : ''
    return `${field} ${first.msg || '参数不合法'}`.trim()
  }
  if (typeof body.detail === 'string') return body.detail
  return body.message || `请求失败（${status}）`
}

function toLogin() {
  tokenStore.clear()
  if (!location.pathname.startsWith('/login')) {
    location.href = '/login'
  }
}

// 刷新令牌：同一时刻只发一个请求，其余 401 排队等它的结果
let refreshing = null
function refreshTokens() {
  if (refreshing) return refreshing
  const rt = tokenStore.refresh
  if (!rt) return Promise.reject(new Error('登录已过期'))

  refreshing = axios
    .post(`${BASE}/auth/refresh`, { refresh_token: rt })
    .then((res) => {
      const body = res.data
      if (!body || body.code !== 0) throw new Error(pickMessage(body, res.status))
      tokenStore.saveTokens(body.data)
      return body.data
    })
    .finally(() => {
      refreshing = null
    })
  return refreshing
}

const request = axios.create({
  baseURL: BASE,
  // 审查提交要走文档解析，默认 10 秒不够
  timeout: 120000
})

request.interceptors.request.use((config) => {
  const token = tokenStore.access
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

request.interceptors.response.use(
  (res) => {
    // 文件下载走二进制，不做结构解包
    if (res.config.responseType === 'blob') return res
    const body = res.data
    if (body && body.code === 0) return body.data
    if (body && typeof body.code === 'number') {
      ElMessage.error(body.message || '请求失败')
      return Promise.reject(new Error(body.message || '请求失败'))
    }
    return body
  },
  async (error) => {
    const { response, config } = error
    if (!response) {
      ElMessage.error('无法连接服务，请确认后端已启动')
      return Promise.reject(error)
    }

    // access 过期：换新令牌后重放原请求（只重试一次，避免死循环）
    if (response.status === 401 && config && !config._retried && tokenStore.refresh) {
      config._retried = true
      try {
        await refreshTokens()
        config.headers.Authorization = `Bearer ${tokenStore.access}`
        return request(config)
      } catch {
        ElMessage.error('登录已过期，请重新登录')
        toLogin()
        return Promise.reject(error)
      }
    }

    if (response.status === 401) {
      ElMessage.error('登录已过期，请重新登录')
      toLogin()
      return Promise.reject(error)
    }

    const message = pickMessage(response.data, response.status)
    ElMessage.error(message)
    return Promise.reject(new Error(message))
  }
)

export default request
