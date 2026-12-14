<template>
  <div class="page-card">
    <h3 class="page-title">用户管理</h3>
    <p class="page-sub">角色决定数据可见范围：个人用户只见自己的任务，企业用户见本企业，管理员见全量</p>

    <div class="filter-bar">
      <el-input
        v-model="query.keyword"
        placeholder="用户名 / 姓名 / 企业 / 手机号"
        clearable
        class="kw"
        @keyup.enter="reload"
        @clear="reload"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
      <el-select v-model="query.role" placeholder="全部角色" clearable class="sel" @change="reload">
        <el-option v-for="r in ROLE_OPTIONS" :key="r.value" :label="r.label" :value="r.value" />
      </el-select>
      <el-select v-model="query.status" placeholder="全部状态" clearable class="sel" @change="reload">
        <el-option label="正常" :value="1" />
        <el-option label="已禁用" :value="0" />
      </el-select>
      <el-button type="primary" @click="reload">查询</el-button>
      <el-button @click="resetQuery">重置</el-button>
    </div>

    <el-table v-loading="loading" :data="rows" stripe border class="table">
      <el-table-column prop="id" label="ID" width="70" />
      <el-table-column label="账号" min-width="180">
        <template #default="{ row }">
          <div class="cell-main">{{ row.username }}</div>
          <div class="cell-sub">{{ row.real_name || '—' }}<span v-if="row.company_name"> · {{ row.company_name }}</span></div>
        </template>
      </el-table-column>
      <el-table-column label="联系方式" min-width="160">
        <template #default="{ row }">
          <div class="cell-sub">{{ row.phone || '—' }}</div>
          <div class="cell-sub">{{ row.email || '' }}</div>
        </template>
      </el-table-column>
      <el-table-column label="角色" width="150">
        <template #default="{ row }">
          <el-tag v-for="r in row.role_codes" :key="r" :type="roleTag(r)" size="small" effect="light" class="role-tag">
            {{ roleText(r) }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="90">
        <template #default="{ row }">
          <el-tag :type="row.status === 1 ? 'success' : 'info'" size="small" effect="dark">
            {{ row.status === 1 ? '正常' : '已禁用' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="task_count" label="审查任务" width="90" align="center" />
      <el-table-column label="最后登录" width="160">
        <template #default="{ row }">
          <span class="cell-sub">{{ row.last_login_at || '从未登录' }}</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="230" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" size="small" :disabled="isSelf(row)" @click="openRoles(row)">改角色</el-button>
          <el-button
            link
            :type="row.status === 1 ? 'danger' : 'success'"
            size="small"
            :disabled="isSelf(row)"
            @click="toggleStatus(row)"
          >
            {{ row.status === 1 ? '禁用' : '启用' }}
          </el-button>
          <el-button link type="warning" size="small" @click="openReset(row)">重置密码</el-button>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty description="没有匹配的用户" :image-size="80" />
      </template>
    </el-table>

    <div class="pager">
      <el-pagination
        v-model:current-page="page"
        v-model:page-size="pageSize"
        :total="total"
        :page-sizes="[10, 20, 50]"
        layout="total, sizes, prev, pager, next"
        background
        @current-change="load"
        @size-change="reload"
      />
    </div>

    <!-- 角色调整 -->
    <el-dialog v-model="roleDlg.visible" title="调整角色" width="420px">
      <p class="dlg-tip">账号：<b>{{ roleDlg.username }}</b></p>
      <el-checkbox-group v-model="roleDlg.codes">
        <el-checkbox v-for="r in ROLE_OPTIONS" :key="r.value" :value="r.value" :label="r.value">
          {{ r.label }}
        </el-checkbox>
      </el-checkbox-group>
      <p class="dlg-note">至少保留一个角色。管理员可查看全量任务，请谨慎授予。</p>
      <template #footer>
        <el-button @click="roleDlg.visible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitRoles">保存</el-button>
      </template>
    </el-dialog>

    <!-- 重置密码 -->
    <el-dialog v-model="resetDlg.visible" title="重置密码" width="420px">
      <p class="dlg-tip">账号：<b>{{ resetDlg.username }}</b></p>
      <el-input v-model="resetDlg.password" type="password" show-password placeholder="新密码（至少 6 位）" />
      <p class="dlg-note">重置后原密码立即失效，需线下告知用户。</p>
      <template #footer>
        <el-button @click="resetDlg.visible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitReset">确认重置</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { listUsers, resetUserPassword, updateUserRoles, updateUserStatus } from '@/api/system'
import { useUserStore } from '@/stores/user'

const ROLE_OPTIONS = [
  { value: 'ADMIN', label: '管理员' },
  { value: 'ENTERPRISE', label: '企业用户' },
  { value: 'INDIVIDUAL', label: '个人用户' }
]

const userStore = useUserStore()
const loading = ref(false)
const submitting = ref(false)
const rows = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)

const query = reactive({ keyword: '', role: '', status: null })

const roleDlg = reactive({ visible: false, id: null, username: '', codes: [] })
const resetDlg = reactive({ visible: false, id: null, username: '', password: '' })

function roleText(code) {
  return ROLE_OPTIONS.find((r) => r.value === code)?.label || code
}

function roleTag(code) {
  return { ADMIN: 'danger', ENTERPRISE: 'warning', INDIVIDUAL: '' }[code] || ''
}

function isSelf(row) {
  return row.id === userStore.user?.id
}

async function load() {
  loading.value = true
  try {
    const data = await listUsers({
      p: page.value,
      page_size: pageSize.value,
      keyword: query.keyword || undefined,
      role: query.role || undefined,
      status: query.status === null || query.status === '' ? undefined : query.status
    })
    rows.value = data.items
    total.value = data.total
  } finally {
    loading.value = false
  }
}

function reload() {
  page.value = 1
  load()
}

function resetQuery() {
  query.keyword = ''
  query.role = ''
  query.status = null
  reload()
}

async function toggleStatus(row) {
  const next = row.status === 1 ? 0 : 1
  const word = next === 1 ? '启用' : '禁用'
  try {
    await ElMessageBox.confirm(`确认${word}账号「${row.username}」？`, '提示', { type: 'warning' })
  } catch {
    return
  }
  await updateUserStatus(row.id, next)
  ElMessage.success(`已${word}`)
  load()
}

function openRoles(row) {
  roleDlg.visible = true
  roleDlg.id = row.id
  roleDlg.username = row.username
  roleDlg.codes = [...row.role_codes]
}

async function submitRoles() {
  if (!roleDlg.codes.length) {
    ElMessage.warning('至少选择一个角色')
    return
  }
  submitting.value = true
  try {
    await updateUserRoles(roleDlg.id, roleDlg.codes)
    ElMessage.success('角色已更新')
    roleDlg.visible = false
    load()
  } finally {
    submitting.value = false
  }
}

function openReset(row) {
  resetDlg.visible = true
  resetDlg.id = row.id
  resetDlg.username = row.username
  resetDlg.password = ''
}

async function submitReset() {
  if ((resetDlg.password || '').length < 6) {
    ElMessage.warning('密码至少 6 位')
    return
  }
  submitting.value = true
  try {
    await resetUserPassword(resetDlg.id, resetDlg.password)
    ElMessage.success('密码已重置')
    resetDlg.visible = false
  } finally {
    submitting.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.filter-bar {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin: 16px 0;
}
.kw {
  width: 260px;
}
.sel {
  width: 150px;
}
.table {
  width: 100%;
}
.cell-main {
  font-weight: 600;
  color: var(--el-text-color-primary);
}
.cell-sub {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  line-height: 1.6;
}
.role-tag {
  margin-right: 4px;
}
.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}
.dlg-tip {
  margin: 0 0 12px;
  color: var(--el-text-color-regular);
}
.dlg-note {
  margin: 12px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
</style>
