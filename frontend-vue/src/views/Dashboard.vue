<template>
  <div>
    <div class="stat-grid">
      <div v-for="item in stats" :key="item.key" class="stat-card">
        <div class="stat-label">{{ item.label }}</div>
        <div class="stat-value" :class="{ accent: item.accent }">
          {{ loading ? '—' : item.value }}
        </div>
      </div>
    </div>

    <div class="page-card" style="margin-bottom: 18px">
      <div class="card-head">
        <div>
          <h3 class="page-title">最近审查任务</h3>
          <p class="page-sub">点击任务查看条款级结果与法条依据</p>
        </div>
        <el-button type="primary" @click="router.push('/review')">
          <el-icon><Plus /></el-icon> 新建审查
        </el-button>
      </div>

      <el-table v-loading="loading" :data="recentTasks" empty-text="还没有审查记录" style="width: 100%">
        <el-table-column prop="task_no" label="任务号" width="170" />
        <el-table-column prop="doc_name" label="文件名" min-width="200" show-overflow-tooltip />
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small" effect="light">
              {{ statusText(row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="进度" width="150">
          <template #default="{ row }">
            <el-progress :percentage="row.progress || 0" :stroke-width="6" />
          </template>
        </el-table-column>
        <el-table-column label="提交时间" width="170">
          <template #default="{ row }">{{ shortTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="90" align="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="router.push(`/tasks/${row.id}`)">查看</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <div class="page-card">
      <h3 class="page-title">最近文书</h3>
      <p class="page-sub">按案情生成的初稿，可导出 docx 后自行修改</p>
      <el-table v-loading="loading" :data="recentDrafts" empty-text="还没有生成过文书" style="width: 100%">
        <el-table-column prop="title" label="标题" min-width="220" show-overflow-tooltip />
        <el-table-column prop="doc_type" label="类型" width="140" />
        <el-table-column prop="status" label="状态" width="110" />
        <el-table-column label="生成时间" width="170">
          <template #default="{ row }">{{ shortTime(row.created_at) }}</template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { dashboard } from '@/api/assist'
import { useUserStore } from '@/stores/user'

const router = useRouter()
const userStore = useUserStore()

const loading = ref(true)
const data = ref({})
const recentTasks = ref([])
const recentDrafts = ref([])

const stats = computed(() => [
  { key: 'review_total', label: '审查任务总数', value: data.value.review_total ?? 0 },
  { key: 'review_success', label: '审查成功', value: data.value.review_success ?? 0, accent: true },
  { key: 'consult_total', label: '法律咨询', value: data.value.consult_total ?? 0 },
  { key: 'draft_total', label: '文书草稿', value: data.value.draft_total ?? 0 },
  { key: 'compliance_total', label: '合规体检', value: data.value.compliance_total ?? 0 }
])

const STATUS = {
  PENDING: { text: '排队中', type: 'info' },
  RUNNING: { text: '审查中', type: 'warning' },
  SUCCESS: { text: '已完成', type: 'success' },
  FAILED: { text: '失败', type: 'danger' }
}
const statusText = (s) => STATUS[s]?.text || s || '-'
const statusType = (s) => STATUS[s]?.type || 'info'

// 后端返回 str(datetime)，可能带微秒，这里只留到秒
function shortTime(value) {
  if (!value) return '-'
  return String(value).replace('T', ' ').slice(0, 19)
}

onMounted(async () => {
  try {
    const res = await dashboard()
    data.value = res || {}
    recentTasks.value = res?.recent_tasks || []
    recentDrafts.value = res?.recent_drafts || []
  } catch {
    // 拦截器已提示
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}
</style>
