import { createRouter, createWebHistory } from 'vue-router'
import { tokenStore } from '@/api/request'

const routes = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/views/Login.vue'),
    meta: { public: true, title: '登录' }
  },
  {
    path: '/register',
    name: 'Register',
    component: () => import('@/views/Register.vue'),
    meta: { public: true, title: '注册' }
  },
  {
    path: '/',
    component: () => import('@/layout/MainLayout.vue'),
    redirect: '/dashboard',
    children: [
      {
        path: 'dashboard',
        name: 'Dashboard',
        component: () => import('@/views/Dashboard.vue'),
        meta: { title: '工作台', icon: 'Odometer' }
      },
      {
        path: 'review',
        name: 'ReviewSubmit',
        component: () => import('@/views/review/ReviewSubmit.vue'),
        meta: { title: '合同审查', icon: 'DocumentChecked' }
      },
      {
        path: 'tasks',
        name: 'TaskList',
        component: () => import('@/views/review/TaskList.vue'),
        meta: { title: '审查任务', icon: 'List' }
      },
      {
        path: 'tasks/:id',
        name: 'ReviewResult',
        component: () => import('@/views/review/ReviewResult.vue'),
        meta: { title: '审查结果', activeMenu: '/tasks', hidden: true }
      },
      {
        path: 'consult',
        name: 'Consult',
        component: () => import('@/views/consult/Consult.vue'),
        meta: { title: '法律咨询', icon: 'ChatDotRound' }
      },
      {
        path: 'draft',
        name: 'Draft',
        component: () => import('@/views/draft/Draft.vue'),
        meta: { title: '文书生成', icon: 'EditPen' }
      },
      {
        path: 'compliance',
        name: 'Compliance',
        component: () => import('@/views/compliance/Compliance.vue'),
        meta: { title: '合规体检', icon: 'FirstAidKit' }
      },
      {
        path: 'knowledge',
        name: 'Knowledge',
        component: () => import('@/views/knowledge/Knowledge.vue'),
        meta: { title: '知识库', icon: 'Reading' }
      },
      {
        path: 'search',
        name: 'SearchPlayground',
        component: () => import('@/views/knowledge/SearchPlayground.vue'),
        meta: { title: '检索调试台', icon: 'DataAnalysis' }
      },
      {
        path: 'system/users',
        name: 'UserManage',
        component: () => import('@/views/system/UserManage.vue'),
        meta: { title: '用户管理', icon: 'User', roles: ['ADMIN'] }
      }
    ]
  },
  { path: '/:pathMatch(.*)*', redirect: '/dashboard' }
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 })
})

router.beforeEach((to) => {
  const logged = !!tokenStore.access
  if (!to.meta.public && !logged) {
    return { path: '/login', query: to.fullPath === '/' ? {} : { redirect: to.fullPath } }
  }
  if (to.meta.public && logged && to.name === 'Login') {
    return { path: '/dashboard' }
  }
  // 页面级角色门禁：菜单已按角色隐藏，这里再拦一次直接输网址的情况
  if (to.meta.roles) {
    const roles = tokenStore.user?.role_codes || tokenStore.user?.roles || []
    if (!to.meta.roles.some((r) => roles.includes(r))) {
      return { path: '/dashboard' }
    }
  }
  return true
})

router.afterEach((to) => {
  document.title = to.meta.title ? `${to.meta.title} · 合同智能审查` : '合同智能审查系统'
})

export default router
