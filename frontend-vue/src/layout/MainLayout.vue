<template>
  <el-container class="layout">
    <el-aside :width="collapsed ? '64px' : '220px'" class="aside">
      <div class="brand">
        <el-icon class="brand-icon"><DocumentChecked /></el-icon>
        <span v-show="!collapsed" class="brand-text">合同智能审查</span>
      </div>

      <el-menu
        :default-active="activeMenu"
        :collapse="collapsed"
        :collapse-transition="false"
        router
        background-color="#1f2d3d"
        text-color="#bfcbd9"
        active-text-color="#ffffff"
        class="menu"
      >
        <el-menu-item v-for="item in menus" :key="item.path" :index="'/' + item.path">
          <el-icon><component :is="item.meta.icon" /></el-icon>
          <template #title>{{ item.meta.title }}</template>
        </el-menu-item>
      </el-menu>
    </el-aside>

    <el-container>
      <el-header class="header">
        <div class="header-left">
          <el-icon class="collapse-btn" @click="collapsed = !collapsed">
            <component :is="collapsed ? 'Expand' : 'Fold'" />
          </el-icon>
          <span class="crumb">{{ route.meta.title || '工作台' }}</span>
        </div>

        <el-dropdown trigger="click" @command="onCommand">
          <span class="user">
            <el-avatar :size="28" class="avatar">{{ avatarText }}</el-avatar>
            <span class="user-name">{{ userStore.displayName }}</span>
            <el-tag v-if="userStore.roleText" size="small" effect="plain" class="role-tag">
              {{ userStore.roleText }}
            </el-tag>
            <el-icon><ArrowDown /></el-icon>
          </span>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="dashboard">工作台</el-dropdown-item>
              <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </el-header>

      <el-main class="main">
        <router-view />
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import { useUserStore } from '@/stores/user'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const collapsed = ref(false)

const menus = computed(() => {
  const root = router.options.routes.find((r) => r.path === '/')
  const roles = userStore.user?.role_codes || userStore.user?.roles || []
  return (root?.children || []).filter((c) => {
    if (!c.meta?.title || c.meta.hidden) return false
    // 带 meta.roles 的页面按角色显隐，避免普通用户看到点不进去的菜单
    if (c.meta.roles && !c.meta.roles.some((r) => roles.includes(r))) return false
    return true
  })
})

// 详情页高亮父级菜单
const activeMenu = computed(() => route.meta.activeMenu || route.path)

const avatarText = computed(() => (userStore.displayName || '?').slice(0, 1).toUpperCase())

async function onCommand(cmd) {
  if (cmd === 'dashboard') {
    router.push('/dashboard')
    return
  }
  if (cmd === 'logout') {
    try {
      await ElMessageBox.confirm('确认退出登录？', '提示', { type: 'warning' })
    } catch {
      return
    }
    await userStore.logout()
    router.replace('/login')
  }
}
</script>

<style scoped>
.layout {
  height: 100%;
}
.aside {
  background: #1f2d3d;
  transition: width 0.2s;
  overflow: hidden;
}
.brand {
  height: 56px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 18px;
  color: #fff;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}
.brand-icon {
  font-size: 20px;
  color: #409eff;
  flex-shrink: 0;
}
.brand-text {
  font-size: 15px;
  font-weight: 600;
  white-space: nowrap;
}
.menu {
  border-right: none;
}
.menu :deep(.el-menu-item.is-active) {
  background: #1e5eff !important;
}
.header {
  height: 56px;
  background: #fff;
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid #e4e7ed;
  padding: 0 20px;
}
.header-left {
  display: flex;
  align-items: center;
  gap: 14px;
}
.collapse-btn {
  font-size: 18px;
  cursor: pointer;
  color: #606266;
}
.crumb {
  font-size: 14px;
  color: #606266;
}
.user {
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
  outline: none;
}
.avatar {
  background: #1e5eff;
  font-size: 13px;
}
.user-name {
  font-size: 14px;
  color: #303133;
}
.role-tag {
  font-size: 11px;
}
.main {
  padding: 20px;
  background: #f4f6f9;
  overflow-y: auto;
}
</style>
