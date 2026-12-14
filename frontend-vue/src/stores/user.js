import { ref, computed } from 'vue'
import { defineStore } from 'pinia'
import { tokenStore } from '@/api/request'
import { logout as logoutApi } from '@/api/auth'

const ROLE_TEXT = {
  ADMIN: '管理员',
  ENTERPRISE: '企业用户',
  INDIVIDUAL: '个人用户'
}

export const useUserStore = defineStore('user', () => {
  const token = ref(tokenStore.access)
  const user = ref(tokenStore.user)

  const isLogin = computed(() => !!token.value)
  const displayName = computed(() => user.value?.real_name || user.value?.username || '未登录')
  const roleText = computed(() => {
    const roles = user.value?.role_codes || user.value?.roles || []
    if (!roles.length) return ''
    return roles.map((r) => ROLE_TEXT[r] || r).join(' / ')
  })
  const isAdmin = computed(() => (user.value?.role_codes || []).includes('ADMIN'))

  function setLogin(data) {
    tokenStore.saveLogin(data)
    token.value = data.access_token
    user.value = data.user || tokenStore.user
  }

  function setUser(next) {
    user.value = next
    localStorage.setItem('lr_user', JSON.stringify(next || null))
  }

  async function logout() {
    try {
      await logoutApi()
    } catch {
      // 登出失败也要清本地状态，否则用户会被卡在"已登录但令牌无效"
    }
    tokenStore.clear()
    token.value = ''
    user.value = null
  }

  return { token, user, isLogin, displayName, roleText, isAdmin, setLogin, setUser, logout }
})
