<template>
  <div class="consult-grid">
    <!-- 左侧：提问 + 历史 -->
    <div class="col-left">
      <div class="page-card">
        <h3 class="page-title">描述你的情况</h3>
        <p class="page-sub">口语化描述即可，系统会先转成规范表述再检索法条</p>

        <el-input
          v-model="question"
          type="textarea"
          :rows="7"
          resize="vertical"
          maxlength="5000"
          show-word-limit
          placeholder="例如：我在公司干了两年没签劳动合同，上个月被辞退，能要求赔偿吗？"
        />

        <div class="mode-row">
          <el-radio-group v-model="mode" size="small">
            <el-radio-button value="auto">自动判断</el-radio-button>
            <el-radio-button value="B">案情咨询</el-radio-button>
            <el-radio-button value="E">法条科普</el-radio-button>
          </el-radio-group>
        </div>

        <el-button type="primary" size="large" class="ask-btn" :loading="asking" @click="onAsk">
          {{ asking ? '正在检索与分析…' : '提交咨询' }}
        </el-button>
        <p class="hint">通常需要 15–45 秒，期间请勿关闭页面。</p>
      </div>

      <div class="page-card history">
        <div class="hist-head">
          <h4>历史咨询</h4>
          <el-button link type="primary" @click="loadHistory">刷新</el-button>
        </div>
        <ul v-loading="histLoading" class="hist-list">
          <li
            v-for="r in history"
            :key="r.id"
            :class="['hist-item', { active: record?.id === r.id }]"
            @click="openHistory(r)"
          >
            <div class="hist-q">{{ r.question }}</div>
            <div class="hist-meta">
              <span class="badge">{{ modeText(r.business_mode) }}</span>
              <span class="dim">{{ shortTime(r.created_at) }}</span>
            </div>
          </li>
          <li v-if="!histLoading && !history.length" class="empty">还没有咨询记录</li>
        </ul>
      </div>
    </div>

    <!-- 右侧：结果 -->
    <div class="col-right">
      <div v-if="asking" class="page-card state">
        <el-icon class="is-loading spin"><Loading /></el-icon>
        <p>正在检索法条并组织答复…</p>
      </div>

      <template v-else-if="record">
        <div class="page-card">
          <div class="res-head">
            <div>
              <h3 class="page-title">{{ modeText(record.business_mode) }}</h3>
              <p class="page-sub q">{{ record.question }}</p>
            </div>
            <el-tag :type="record.guard_status === 'PASSED' ? 'success' : 'warning'" effect="light">
              {{ record.guard_status === 'PASSED' ? '法条校验通过' : '待人工复核' }}
            </el-tag>
          </div>

          <el-alert
            v-if="record.guard_status && record.guard_status !== 'PASSED'"
            :title="`引用校验未通过${record.guard_message ? '：' + record.guard_message : ''}`"
            type="warning"
            :closable="false"
            show-icon
            class="mb"
          />

          <section v-if="answer.case_summary_plain" class="block">
            <h5>情况梳理</h5>
            <p class="text">{{ answer.case_summary_plain }}</p>
          </section>

          <section v-if="answer.action_route?.length" class="block">
            <h5>建议步骤</h5>
            <div class="routes">
              <div v-for="(step, i) in answer.action_route" :key="i" class="route">
                <div class="route-idx">{{ step.step || i + 1 }}</div>
                <div class="route-body">
                  <div class="route-title">{{ step.name }}</div>
                  <p v-if="step.plain_guide" class="text">{{ step.plain_guide }}</p>
                  <p v-if="step.channel" class="route-channel">渠道：{{ step.channel }}</p>
                  <div v-if="step.materials?.length" class="materials">
                    <span class="lbl">需准备</span>
                    <span v-for="(m, j) in step.materials" :key="j" class="mat">{{ m }}</span>
                  </div>
                  <div v-if="step.evidences?.length" class="evs">
                    <span v-for="(ev, j) in step.evidences.slice(0, 3)" :key="j" class="ev">
                      {{ ev.law_name }}·{{ ev.article_no }}
                    </span>
                  </div>
                </div>
              </div>
            </div>
          </section>

          <section v-if="answer.evidence_checklist?.length" class="block">
            <h5>证据清单</h5>
            <el-table :data="answer.evidence_checklist" size="small" border>
              <el-table-column prop="item" label="材料" width="200" />
              <el-table-column prop="why" label="为什么需要" min-width="240" />
              <el-table-column prop="how_to_get" label="怎么取得" min-width="240" />
            </el-table>
          </section>

          <section v-if="answer.criminal_risk_note" class="block">
            <h5>刑事风险提示</h5>
            <p class="text dim">{{ answer.criminal_risk_note }}</p>
          </section>

          <section v-if="answer.precedent_hint" class="block">
            <h5>类案参考</h5>
            <p class="text dim">{{ answer.precedent_hint }}</p>
          </section>

          <section v-if="answer.public_resources?.length" class="block">
            <h5>可用公共资源</h5>
            <div class="resources">
              <span v-for="(r, i) in answer.public_resources" :key="i" class="res">{{ r }}</span>
            </div>
          </section>

          <p class="disclaimer">{{ record.disclaimer }}</p>
        </div>
      </template>

      <div v-else class="page-card state">
        <el-empty description="提交问题后，这里会显示结论、步骤与证据清单" />
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { consultAsk, consultDetail, consultRecords } from '@/api/assist'

const question = ref('')
const mode = ref('auto')
const asking = ref(false)
const record = ref(null)

const history = ref([])
const histLoading = ref(false)

const MODE_TEXT = { B: '案情咨询', E: '法条科普', A: '合同审查', C: '文书生成', D: '合规体检', BLOCKED: '已拦截' }
const modeText = (m) => MODE_TEXT[m] || '综合答复'

const answer = computed(() => record.value?.answer || {})

function shortTime(value) {
  if (!value) return '-'
  return String(value).replace('T', ' ').slice(0, 16)
}

async function onAsk() {
  const q = question.value.trim()
  if (q.length < 5) {
    ElMessage.warning('请把情况描述得具体一些（至少 5 个字）')
    return
  }
  asking.value = true
  record.value = null
  try {
    record.value = await consultAsk({ question: q, mode: mode.value })
    await loadHistory()
  } catch {
    // 拦截器已提示
  } finally {
    asking.value = false
  }
}

async function loadHistory() {
  histLoading.value = true
  try {
    const res = await consultRecords({ page: 1, page_size: 20 })
    history.value = res?.items || []
  } catch {
    // 拦截器已提示
  } finally {
    histLoading.value = false
  }
}

async function openHistory(row) {
  try {
    const detail = await consultDetail(row.id)
    record.value = {
      id: detail.id,
      question: detail.question,
      answer: detail.answer?.data || {},
      guard_status: detail.answer?.guard?.status,
      guard_message: detail.answer?.guard?.message,
      disclaimer: detail.answer?.disclaimer,
      business_mode: row.business_mode || detail.answer?.data?.business_mode
    }
  } catch {
    // 拦截器已提示
  }
}

onMounted(loadHistory)
</script>

<style scoped>
.consult-grid {
  display: grid;
  grid-template-columns: 380px minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}

.col-left,
.col-right {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}

.mode-row {
  margin-top: 12px;
}

.ask-btn {
  width: 100%;
  margin-top: 14px;
}

.hint {
  margin: 10px 0 0;
  font-size: 12px;
  color: #a8abb2;
  text-align: center;
}

.history {
  padding: 16px 18px;
}

.hist-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.hist-head h4 {
  margin: 0;
  font-size: 14px;
}

.hist-list {
  list-style: none;
  margin: 0;
  padding: 0;
  max-height: 380px;
  overflow-y: auto;
}

.hist-item {
  padding: 10px 10px;
  border-radius: 6px;
  cursor: pointer;
}

.hist-item:hover {
  background: #f5f7fa;
}

.hist-item.active {
  background: #eef3ff;
}

.hist-q {
  font-size: 13px;
  color: #303133;
  line-height: 1.6;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.hist-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 5px;
}

.badge {
  font-size: 11px;
  padding: 0 6px;
  border-radius: 3px;
  background: #f0f2f5;
  color: #606266;
}

.dim {
  color: #909399;
  font-size: 12px;
}

.empty {
  padding: 24px 0;
  text-align: center;
  color: #a8abb2;
  font-size: 13px;
}

.state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  padding: 60px 24px;
  color: #909399;
}

.spin {
  font-size: 30px;
  color: #1e5eff;
}

.res-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.q {
  margin-bottom: 6px;
}

.mb {
  margin-bottom: 16px;
}

.block {
  margin-top: 22px;
}

.block h5 {
  margin: 0 0 10px;
  font-size: 13px;
  font-weight: 600;
  color: #909399;
  letter-spacing: 0.5px;
}

.text {
  margin: 0;
  font-size: 14px;
  line-height: 1.9;
  color: #303133;
  white-space: pre-wrap;
}

.routes {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.route {
  display: flex;
  gap: 14px;
}

.route-idx {
  flex: none;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: #1e5eff;
  color: #fff;
  font-size: 13px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.route-body {
  flex: 1;
  min-width: 0;
  padding-bottom: 14px;
  border-bottom: 1px dashed #ebeef5;
}

.route:last-child .route-body {
  border-bottom: none;
  padding-bottom: 0;
}

.route-title {
  font-size: 14px;
  font-weight: 600;
  margin-bottom: 6px;
}

.route-channel {
  margin: 6px 0 0;
  font-size: 13px;
  color: #606266;
}

.materials {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.lbl {
  font-size: 12px;
  color: #909399;
}

.mat {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 4px;
  background: #f5f7fa;
  color: #606266;
}

.evs {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.ev {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 4px;
  background: #eef3ff;
  color: #1e5eff;
}

.resources {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.res {
  font-size: 13px;
  padding: 4px 10px;
  border-radius: 14px;
  background: #f0f9eb;
  color: #3f6b2b;
}

.disclaimer {
  margin: 22px 0 0;
  padding-top: 12px;
  border-top: 1px dashed #ebeef5;
  font-size: 12px;
  color: #a8abb2;
  line-height: 1.7;
}

@media (max-width: 1200px) {
  .consult-grid {
    grid-template-columns: 1fr;
  }
}
</style>
