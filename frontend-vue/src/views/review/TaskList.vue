<template>
  <div class="page-card">
    <div class="card-head">
      <div>
        <h3 class="page-title">审查任务</h3>
        <p class="page-sub">按提交时间倒序，进行中的任务会每 3 秒自动刷新</p>
      </div>
      <div class="head-actions">
        <el-input
          v-model="keyword"
          placeholder="按合同名称搜索"
          clearable
          style="width: 220px"
          @keyup.enter="reload"
          @clear="reload"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-select v-model="status" placeholder="全部状态" clearable style="width: 140px" @change="reload">
          <el-option label="排队中" value="PENDING" />
          <el-option label="审查中" value="RUNNING" />
          <el-option label="已完成" value="SUCCESS" />
          <el-option label="失败" value="FAILED" />
        </el-select>
        <el-button type="primary" @click="router.push('/review')">
          <el-icon><Plus /></el-icon> 新建审查
        </el-button>
      </div>
    </div>

    <el-table
      v-loading="loading"
      :data="rows"
      empty-text="没有符合条件的任务"
      style="width: 100%"
      @row-click="(row) => router.push(`/tasks/${row.id}`)"
      row-class-name="clickable-row"
    >
      <el-table-column prop="task_no" label="任务号" width="168" />
      <el-table-column prop="doc_name" label="合同名称" min-width="200" show-overflow-tooltip />
      <el-table-column prop="our_role" label="立场" width="76" />
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusType(row.status)" size="small" effect="light">
            {{ statusText(row.status) }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="进度" width="140">
        <template #default="{ row }">
          <el-progress
            :percentage="row.progress || 0"
            :stroke-width="6"
            :status="row.status === 'FAILED' ? 'exception' : undefined"
          />
        </template>
      </el-table-column>
      <el-table-column label="风险（高/中/低）" width="150">
        <template #default="{ row }">
          <template v-if="row.status === 'SUCCESS'">
            <span class="risk-num high">{{ row.risk_high || 0 }}</span>
            <span class="risk-sep">/</span>
            <span class="risk-num medium">{{ row.risk_medium || 0 }}</span>
            <span class="risk-sep">/</span>
            <span class="risk-num low">{{ row.risk_low || 0 }}</span>
          </template>
          <span v-else class="muted">—</span>
        </template>
      </el-table-column>
      <el-table-column label="公平性" width="90">
        <template #default="{ row }">
          <span v-if="row.fairness_grade" class="grade">{{ row.fairness_grade }}</span>
          <span v-else class="muted">—</span>
        </template>
      </el-table-column>
      <el-table-column label="提交时间" width="168">
        <template #default="{ row }">{{ shortTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="150" align="right">
        <template #default="{ row }">
          <el-button link type="primary" @click.stop="router.push(`/tasks/${row.id}`)">查看</el-button>
          <el-button
            v-if="row.status === 'SUCCESS'"
            link
            type="primary"
            @click.stop="onExport(row)"
          >
            导出
          </el-button>
          <el-button link type="danger" @click.stop="onDelete(row)">删除</el-button>
        </template>
      </el-table-column>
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
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { deleteTask, exportReport, listTasks } from '@/api/review'

const router = useRouter()

const rows = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const keyword = ref('')
const status = ref('')
const loading = ref(false)

let timer = null

const STATUS = {
  PENDING: { text: '排队中', type: 'info' },
  RUNNING: { text: '审查中', type: 'warning' },
  SUCCESS: { text: '已完成', type: 'success' },
  FAILED: { text: '失败', type: 'danger' }
}
const statusText = (s) => STATUS[s]?.text || s || '-'
const statusType = (s) => STATUS[s]?.type || 'info'

function shortTime(value) {
  if (!value) return '-'
  return String(value).replace('T', ' ').slice(0, 19)
}

function scheduleRefresh() {
  clearTimeout(timer)
  const running = rows.value.some((r) => r.status === 'PENDING' || r.status === 'RUNNING')
  if (!running) return
  timer = setTimeout(() => load(true), 3000)
}

async function load(silent = false) {
  if (!silent) loading.value = true
  try {
    const res = await listTasks({
      page: page.value,
      page_size: pageSize.value,
      status: status.value || undefined,
      keyword: keyword.value || undefined
    })
    rows.value = res?.items || []
    total.value = res?.total || 0
    scheduleRefresh()
  } catch {
    // 拦截器已提示
  } finally {
    loading.value = false
  }
}

function reload() {
  page.value = 1
  load()
}

async function onExport(row) {
  try {
    const res = await exportReport(row.id)
    const blob = new Blob([res.data], {
      type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${row.task_no}_${row.doc_name.replace(/\.[^.]+$/, '')}_审查报告.docx`
    a.click()
    URL.revokeObjectURL(url)
  } catch {
    // 拦截器已提示
  }
}

async function onDelete(row) {
  try {
    await ElMessageBox.confirm(`确定删除任务「${row.doc_name}」？删除后列表不再显示。`, '删除确认', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消'
    })
  } catch {
    return
  }
  try {
    await deleteTask(row.id)
    ElMessage.success('已删除')
    load()
  } catch {
    // 拦截器已提示
  }
}

onMounted(() => load())
onBeforeUnmount(() => clearTimeout(timer))
</script>

<style scoped>
.card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 4px;
}

.head-actions {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}

.risk-num {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.risk-num.high {
  color: #f56c6c;
}

.risk-num.medium {
  color: #e6a23c;
}

.risk-num.low {
  color: #67c23a;
}

.risk-sep {
  margin: 0 4px;
  color: #dcdfe6;
}

.grade {
  font-weight: 600;
  color: #1e5eff;
}

.muted {
  color: #c0c4cc;
}

:deep(.clickable-row) {
  cursor: pointer;
}
</style>
