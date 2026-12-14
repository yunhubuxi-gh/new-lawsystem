<template>
  <div class="result-page">
    <!-- 顶部：任务信息 -->
    <div class="page-card head-card">
      <div class="head-left">
        <el-button text class="back" @click="router.push('/tasks')">
          <el-icon><ArrowLeft /></el-icon> 返回列表
        </el-button>
        <div class="title-row">
          <h3 class="page-title">{{ task?.doc_name || '加载中…' }}</h3>
          <el-tag :type="statusType(task?.status)" size="small" effect="light">
            {{ statusText(task?.status) }}
          </el-tag>
        </div>
        <p class="page-sub meta">
          <span>任务号 {{ task?.task_no || '-' }}</span>
          <span v-if="task?.our_role">立场 {{ task.our_role }}</span>
          <span v-if="task?.doc_type">类型 {{ task.doc_type }}</span>
          <span v-if="task?.elapsed_ms">耗时 {{ (task.elapsed_ms / 1000).toFixed(1) }} 秒</span>
          <span v-if="task?.created_at">提交 {{ shortTime(task.created_at) }}</span>
        </p>
      </div>
      <el-button
        v-if="task?.status === 'SUCCESS'"
        type="primary"
        plain
        :loading="exporting"
        @click="onExport"
      >
        <el-icon><Download /></el-icon> 导出报告
      </el-button>
    </div>

    <!-- 进行中 / 失败 -->
    <div v-if="task && task.status !== 'SUCCESS'" class="page-card state-card">
      <template v-if="task.status === 'FAILED'">
        <el-result icon="error" title="审查失败" :sub-title="task.error_msg || '模型或解析环节出错，可重试'">
          <template #extra>
            <el-button type="primary" @click="router.push('/review')">重新提交</el-button>
          </template>
        </el-result>
      </template>
      <template v-else>
        <div class="running">
          <el-progress
            type="dashboard"
            :percentage="task.progress || 0"
            :width="150"
            :stroke-width="10"
          />
          <div class="running-text">
            <h4>{{ task.stage || '任务排队中' }}</h4>
            <p>审查为异步任务，页面会自动刷新，无需手动重试。</p>
            <p class="dim">已完成 {{ task.progress || 0 }}%，单份合同通常 30–60 秒。</p>
          </div>
        </div>
      </template>
    </div>

    <!-- 报告 -->
    <template v-if="report">
      <div class="stat-grid">
        <div class="stat-card">
          <div class="stat-label">识别条款</div>
          <div class="stat-value">{{ report.clause_count }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">高风险</div>
          <div class="stat-value danger">{{ report.risk_high }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">中风险</div>
          <div class="stat-value warning">{{ report.risk_medium }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">低风险</div>
          <div class="stat-value ok">{{ report.risk_low }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">公平性等级</div>
          <div class="stat-value accent">{{ report.fairness_grade || '—' }}</div>
        </div>
      </div>

      <el-alert
        v-if="guardText"
        :title="guardText"
        :type="guardType"
        :closable="false"
        show-icon
        class="guard"
      />

      <div class="split">
        <!-- 左：条款导航 -->
        <div class="page-card clause-nav">
          <div class="nav-head">
            <h4>条款清单</h4>
            <span class="dim">{{ report.clauses.length }} 条</span>
          </div>
          <ul class="nav-list">
            <li
              v-for="(c, i) in report.clauses"
              :key="c.id || i"
              :class="['nav-item', { active: i === activeIndex }]"
              @click="activeIndex = i"
            >
              <span class="dot" :class="riskClass(c.risk_level)"></span>
              <div class="nav-body">
                <div class="nav-title">{{ c.risk_type || '条款风险' }}</div>
                <div class="nav-snippet">{{ snippet(c.clause_text) }}</div>
              </div>
              <span class="nav-badge" :class="riskClass(c.risk_level)">
                {{ shortRisk(c.risk_level) }}
              </span>
            </li>
            <li v-if="!report.clauses.length" class="empty">本次未识别出条款风险</li>
          </ul>
        </div>

        <!-- 右：详情 -->
        <div class="page-card detail">
          <template v-if="current">
            <div class="detail-head">
              <div class="detail-title">
                <span class="idx">{{ activeIndex + 1 }}</span>
                <h4>{{ current.risk_type || '条款风险' }}</h4>
                <el-tag :type="riskTag(current.risk_level)" size="small" effect="dark">
                  {{ current.risk_level || '未分级' }}
                </el-tag>
                <el-tag v-if="current.stance" size="small" effect="plain" type="info">
                  立场 {{ stanceText(current.stance) }}
                </el-tag>
              </div>
            </div>

            <section class="block">
              <h5>条款原文</h5>
              <div class="quote">{{ current.quoted_span || current.clause_text }}</div>
            </section>

            <section v-if="current.risk_interpretation" class="block">
              <h5>风险说明</h5>
              <p class="text">{{ current.risk_interpretation }}</p>
            </section>

            <section v-if="current.plain_explanation" class="block">
              <h5>通俗解释</h5>
              <p class="text dim">{{ current.plain_explanation }}</p>
            </section>

            <section v-if="current.suggestion" class="block">
              <h5>修改建议</h5>
              <div class="suggest">{{ current.suggestion }}</div>
            </section>

            <section class="block">
              <h5>法条依据</h5>
              <div v-if="current.evidences?.length" class="evidences">
                <div v-for="(ev, i) in current.evidences" :key="i" class="evidence">
                  <div class="ev-head">
                    <span class="ev-law">{{ ev.law_name || '法条 #' + ev.article_id }}</span>
                    <span class="ev-no">{{ ev.article_no || '' }}</span>
                    <span v-if="scoreText(ev)" class="ev-score">{{ scoreText(ev) }}</span>
                  </div>
                  <p v-if="ev.text" class="ev-text">{{ ev.text }}</p>
                </div>
              </div>
              <p v-else class="dim small">该条款未关联到法条，结论仅基于合同文本判断。</p>
            </section>
          </template>
          <el-empty v-else description="左侧选择一条条款查看详情" />
        </div>
      </div>

      <div class="page-card summary">
        <h4>总体结论</h4>
        <p class="text">{{ report.overall_summary || '（无）' }}</p>
        <template v-if="report.fairness_rationale">
          <h4 class="mt">公平性说明</h4>
          <p class="text">{{ report.fairness_rationale }}</p>
        </template>
        <p class="disclaimer">{{ report.disclaimer }}</p>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { exportReport, getReport, getTask } from '@/api/review'

const route = useRoute()
const router = useRouter()

const taskId = Number(route.params.id)
const task = ref(null)
const report = ref(null)
const activeIndex = ref(0)
const exporting = ref(false)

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

const RISK = {
  高风险: { cls: 'high', tag: 'danger', short: '高' },
  中风险: { cls: 'medium', tag: 'warning', short: '中' },
  低风险: { cls: 'low', tag: 'success', short: '低' }
}
const riskClass = (l) => RISK[l]?.cls || 'gray'
const riskTag = (l) => RISK[l]?.tag || 'info'
const shortRisk = (l) => RISK[l]?.short || '—'

// 模型输出的 stance 是英文枚举，页面要显示中文
const STANCE = { favorable: '对我方有利', adverse: '对我方不利', neutral: '中性' }
const stanceText = (s) => STANCE[s] || s

const current = computed(() => report.value?.clauses?.[activeIndex.value] || null)

// 后端 guard_status 取值：PASSED / REJECTED_RETRIED / DEGRADED
const guardText = computed(() => {
  const r = report.value
  if (!r) return ''
  const msg = r.guard_message ? `：${r.guard_message}` : ''
  switch (r.guard_status) {
    case 'PASSED':
      return '法条引用校验通过，结论中的法条均能在知识库中定位。'
    case 'REJECTED_RETRIED':
      return `首次法条引用校验未通过，系统已自动重试并修复${msg}`
    case 'DEGRADED':
      return `法条引用校验环节降级，结论未经完整校验${msg}，请重点人工复核。`
    default:
      return r.guard_status ? `法条引用校验状态：${r.guard_status}${msg}` : ''
  }
})

const guardType = computed(() => (report.value?.guard_status === 'PASSED' ? 'success' : 'warning'))

function snippet(text) {
  if (!text) return ''
  const t = String(text).replace(/\s+/g, ' ').trim()
  return t.length > 42 ? `${t.slice(0, 42)}…` : t
}

function scoreText(ev) {
  const s = ev.score ?? ev.relevance_score
  if (s === null || s === undefined) return ''
  const n = Number(s)
  if (Number.isNaN(n)) return ''
  return n.toFixed(2)
}

async function pollTask() {
  try {
    task.value = await getTask(taskId)
  } catch {
    return
  }
  const st = task.value?.status
  if (st === 'SUCCESS') {
    await loadReport()
  } else if (st === 'PENDING' || st === 'RUNNING') {
    timer = setTimeout(pollTask, 2000)
  }
}

async function loadReport() {
  try {
    report.value = await getReport(taskId)
    activeIndex.value = 0
  } catch (e) {
    // 已完成但报告读取失败，保留状态页
  }
}

async function onExport() {
  exporting.value = true
  try {
    const res = await exportReport(taskId)
    const blob = new Blob([res.data], {
      type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${task.value?.task_no || taskId}_审查报告.docx`
    a.click()
    URL.revokeObjectURL(url)
    ElMessage.success('已开始下载')
  } catch {
    // 拦截器已提示
  } finally {
    exporting.value = false
  }
}

onMounted(pollTask)
onBeforeUnmount(() => clearTimeout(timer))
</script>

<style scoped>
.result-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.head-card {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.back {
  margin-bottom: 6px;
  padding-left: 0;
  color: #909399;
}

.title-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.title-row .page-title {
  margin: 0;
}

.meta {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin: 8px 0 0;
}

.meta span {
  position: relative;
}

.meta span + span::before {
  content: '·';
  margin-right: 16px;
  color: #dcdfe6;
}

.state-card {
  padding: 12px 24px;
}

.running {
  display: flex;
  align-items: center;
  gap: 36px;
  padding: 16px 8px;
}

.running-text h4 {
  margin: 0 0 8px;
  font-size: 16px;
}

.running-text p {
  margin: 0 0 4px;
  font-size: 13px;
  color: #606266;
}

.stat-value.danger {
  color: #f56c6c;
}

.stat-value.warning {
  color: #e6a23c;
}

.stat-value.ok {
  color: #67c23a;
}

.guard {
  border-radius: 8px;
}

.split {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  gap: 16px;
  align-items: stretch;
}

.clause-nav {
  padding: 0;
  display: flex;
  flex-direction: column;
  max-height: calc(100vh - 220px);
}

.nav-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding: 16px 18px 10px;
  border-bottom: 1px solid #f0f2f5;
}

.nav-head h4 {
  margin: 0;
  font-size: 15px;
}

.nav-list {
  list-style: none;
  margin: 0;
  padding: 8px;
  overflow-y: auto;
  flex: 1;
}

.nav-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 6px;
  cursor: pointer;
  transition: background 0.15s;
}

.nav-item:hover {
  background: #f5f7fa;
}

.nav-item.active {
  background: #eef3ff;
}

.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  margin-top: 6px;
  flex: none;
  background: #c0c4cc;
}

.dot.high {
  background: #f56c6c;
}

.dot.medium {
  background: #e6a23c;
}

.dot.low {
  background: #67c23a;
}

.nav-body {
  min-width: 0;
  flex: 1;
}

.nav-title {
  font-size: 13px;
  font-weight: 600;
  color: #303133;
  margin-bottom: 3px;
}

.nav-snippet {
  font-size: 12px;
  color: #909399;
  line-height: 1.5;
}

.nav-badge {
  flex: none;
  font-size: 12px;
  padding: 1px 6px;
  border-radius: 4px;
  background: #f4f4f5;
  color: #909399;
}

.nav-badge.high {
  background: #fef0f0;
  color: #f56c6c;
}

.nav-badge.medium {
  background: #fdf6ec;
  color: #e6a23c;
}

.nav-badge.low {
  background: #f0f9eb;
  color: #67c23a;
}

.empty {
  padding: 24px 12px;
  text-align: center;
  color: #a8abb2;
  font-size: 13px;
}

.detail {
  max-height: calc(100vh - 220px);
  overflow-y: auto;
}

.detail-title {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 6px;
}

.detail-title h4 {
  margin: 0;
  font-size: 16px;
}

.idx {
  width: 24px;
  height: 24px;
  border-radius: 6px;
  background: #f0f2f5;
  color: #606266;
  font-size: 13px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.block {
  margin-top: 20px;
}

.block h5 {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: #909399;
  letter-spacing: 0.5px;
}

.quote {
  padding: 12px 14px;
  background: #fafafa;
  border-left: 3px solid #dcdfe6;
  border-radius: 4px;
  font-size: 13px;
  line-height: 1.85;
  color: #303133;
  white-space: pre-wrap;
}

.text {
  margin: 0;
  font-size: 14px;
  line-height: 1.85;
  color: #303133;
  white-space: pre-wrap;
}

.suggest {
  padding: 12px 14px;
  background: #f0f9eb;
  border-radius: 6px;
  font-size: 14px;
  line-height: 1.85;
  color: #3f6b2b;
  white-space: pre-wrap;
}

.evidences {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.evidence {
  border: 1px solid #ebeef5;
  border-radius: 6px;
  padding: 10px 12px;
}

.ev-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 6px;
}

.ev-law {
  font-size: 13px;
  font-weight: 600;
  color: #1e5eff;
}

.ev-no {
  font-size: 13px;
  color: #303133;
}

.ev-score {
  margin-left: auto;
  font-size: 12px;
  color: #a8abb2;
  font-variant-numeric: tabular-nums;
}

.ev-text {
  margin: 0;
  font-size: 13px;
  line-height: 1.75;
  color: #606266;
  white-space: pre-wrap;
}

.summary h4 {
  margin: 0 0 8px;
  font-size: 14px;
}

.summary .mt {
  margin-top: 18px;
}

.disclaimer {
  margin: 18px 0 0;
  padding-top: 12px;
  border-top: 1px dashed #ebeef5;
  font-size: 12px;
  color: #a8abb2;
  line-height: 1.7;
}

.dim {
  color: #909399;
}

.small {
  font-size: 13px;
}

@media (max-width: 1100px) {
  .split {
    grid-template-columns: 1fr;
  }

  .clause-nav,
  .detail {
    max-height: none;
  }
}
</style>
