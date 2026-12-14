<template>
  <div class="comp-grid">
    <!-- 左：问卷 -->
    <div class="col-left">
      <div class="page-card">
        <h3 class="page-title">合规风险体检</h3>
        <p class="page-sub">按实际经营情况如实填写，系统据此检索法条并给出风险清单</p>

        <el-form label-position="top">
          <el-form-item label="体检对象">
            <el-radio-group v-model="form.subject_type">
              <el-radio-button value="enterprise">企业</el-radio-button>
              <el-radio-button value="personal">个人</el-radio-button>
            </el-radio-group>
          </el-form-item>

          <el-form-item label="所属行业">
            <el-input v-model="form.industry" placeholder="例如：餐饮、制造、软件开发" maxlength="50" />
          </el-form-item>

          <el-form-item label="用工规模">
            <el-select v-model="form.scale" placeholder="请选择" clearable style="width: 100%">
              <el-option label="微型（10 人以下）" value="微型" />
              <el-option label="小型（10–100 人）" value="小型" />
              <el-option label="中型（100–500 人）" value="中型" />
              <el-option label="大型（500 人以上）" value="大型" />
            </el-select>
          </el-form-item>
        </el-form>

        <el-divider content-position="left">问卷</el-divider>

        <div class="questions">
          <div v-for="(q, i) in QUESTIONS" :key="q.key" class="question">
            <p class="q-title">{{ i + 1 }}. {{ q.title }}</p>
            <el-radio-group v-model="answers[q.key]" size="small">
              <el-radio-button v-for="o in OPTIONS" :key="o" :value="o">{{ o }}</el-radio-button>
            </el-radio-group>
          </div>
        </div>

        <el-button type="primary" size="large" class="check-btn" :loading="checking" @click="onCheck">
          {{ checking ? '正在体检…' : '开始体检' }}
        </el-button>
        <p class="hint">已答 {{ answeredCount }} / {{ QUESTIONS.length }} 项，体检通常需要 30–50 秒。</p>
      </div>

      <div class="page-card history">
        <div class="hist-head">
          <h4>历史体检</h4>
          <el-button link type="primary" @click="loadHistory">刷新</el-button>
        </div>
        <ul v-loading="histLoading" class="hist-list">
          <li
            v-for="r in history"
            :key="r.id"
            :class="['hist-item', { active: report?.id === r.id }]"
            @click="openHistory(r)"
          >
            <div class="hist-title">
              <span>{{ r.industry || (r.subject_type === 'enterprise' ? '企业' : '个人') }}体检</span>
              <span class="score" :class="scoreClass(r.score)">{{ r.score }} 分</span>
            </div>
            <div class="hist-meta dim">{{ shortTime(r.created_at) }} · {{ r.risk_items?.length || 0 }} 项风险</div>
          </li>
          <li v-if="!histLoading && !history.length" class="empty">还没有体检记录</li>
        </ul>
      </div>
    </div>

    <!-- 右：结果 -->
    <div class="col-right">
      <div v-if="checking" class="page-card state">
        <el-icon class="is-loading spin"><Loading /></el-icon>
        <p>正在比对法条并生成风险清单…</p>
      </div>

      <template v-else-if="report">
        <div class="page-card">
          <div class="score-head">
            <div class="score-ring" :class="scoreClass(report.score)">
              <span class="score-num">{{ report.score }}</span>
              <span class="score-unit">分</span>
            </div>
            <div class="score-info">
              <h3>{{ gradeText(report.score) }}</h3>
              <p class="dim">
                {{ report.subject_type === 'enterprise' ? '企业' : '个人' }}
                <span v-if="report.industry">· {{ report.industry }}</span>
                <span v-if="report.scale">· {{ report.scale }}</span>
                <span v-if="report.created_at"> · {{ shortTime(report.created_at) }}</span>
              </p>
              <p v-if="report.score_rule" class="rule">{{ report.score_rule }}</p>
            </div>
          </div>

          <el-alert
            v-if="report.guard_status && report.guard_status !== 'PASSED'"
            title="部分结论未检索到直接法条依据，已在下方标注，建议咨询主管部门确认"
            type="warning"
            :closable="false"
            show-icon
            class="mb"
          />

          <section v-if="report.summary" class="block">
            <h5>总体结论</h5>
            <p class="text">{{ report.summary }}</p>
          </section>

          <section class="block">
            <h5>风险清单（{{ report.risk_items?.length || 0 }} 项）</h5>
            <div v-if="report.risk_items?.length" class="risks">
              <div v-for="(item, i) in report.risk_items" :key="i" class="risk">
                <div class="risk-head">
                  <el-tag :type="sevTag(item.severity)" size="small" effect="dark">
                    {{ item.severity }}风险
                  </el-tag>
                  <span class="risk-name">{{ item.risk_name }}</span>
                </div>
                <p v-if="item.suggestion" class="risk-suggest">{{ item.suggestion }}</p>
                <div v-if="item.evidences?.length" class="evs">
                  <div v-for="(ev, j) in item.evidences.slice(0, 2)" :key="j" class="ev">
                    <span class="ev-law">{{ ev.law_name }} · {{ ev.article_no }}</span>
                    <span class="ev-text">{{ ev.text }}</span>
                  </div>
                </div>
                <p v-else class="dim no-ev">未检索到直接法条依据，建议向主管部门确认。</p>
              </div>
            </div>
            <p v-else class="dim">本次未发现明显合规风险。</p>
          </section>

          <p class="disclaimer">{{ report.disclaimer }}</p>
        </div>
      </template>

      <div v-else class="page-card state">
        <el-empty description="填写问卷后开始体检，右侧显示得分与风险清单" />
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { complianceCheck, complianceDetail, complianceList } from '@/api/assist'

const OPTIONS = ['是', '否', '部分', '不清楚']

const QUESTIONS = [
  { key: '书面劳动合同', title: '是否与全部员工签订了书面劳动合同？' },
  { key: '社会保险', title: '是否依法为全部员工缴纳社会保险？' },
  { key: '消防验收', title: '经营场所是否通过消防验收或备案？' },
  { key: '裁员程序', title: '近一年是否有裁员、辞退或大规模人员调整？' },
  { key: '劳务派遣', title: '是否使用劳务派遣或外包用工？' },
  { key: '合同条款', title: '对外签订的合同是否均为书面且条款明确（价款、交付、违约）？' },
  { key: '保密竞业', title: '是否与关键岗位员工签署保密或竞业限制协议？' },
  { key: '规章制度', title: '员工手册等规章制度是否经民主程序制定并公示？' }
]

const form = reactive({ subject_type: 'enterprise', industry: '', scale: '' })
const answers = reactive({})
const checking = ref(false)
const report = ref(null)

const history = ref([])
const histLoading = ref(false)

const answeredCount = computed(() => Object.values(answers).filter(Boolean).length)

function shortTime(value) {
  if (!value) return '-'
  return String(value).replace('T', ' ').slice(0, 16)
}

const scoreClass = (s) => (s >= 80 ? 'good' : s >= 60 ? 'warn' : 'bad')
const gradeText = (s) => (s >= 80 ? '合规状况良好' : s >= 60 ? '存在明显风险，需整改' : '风险较高，建议优先整改')

const SEV = { 高: 'danger', 中: 'warning', 低: 'success' }
const sevTag = (s) => SEV[s] || 'info'

async function onCheck() {
  if (answeredCount.value < QUESTIONS.length) {
    ElMessage.warning(`还有 ${QUESTIONS.length - answeredCount.value} 题未作答`)
    return
  }
  const payload = {}
  QUESTIONS.forEach((q) => {
    payload[q.title] = answers[q.key]
  })

  checking.value = true
  report.value = null
  try {
    report.value = await complianceCheck({
      subject_type: form.subject_type,
      industry: form.industry || undefined,
      scale: form.scale || undefined,
      answers: payload
    })
    await loadHistory()
  } catch {
    // 拦截器已提示
  } finally {
    checking.value = false
  }
}

async function loadHistory() {
  histLoading.value = true
  try {
    const res = await complianceList({ page: 1, page_size: 20 })
    history.value = res?.items || []
  } catch {
    // 拦截器已提示
  } finally {
    histLoading.value = false
  }
}

async function openHistory(row) {
  try {
    const detail = await complianceDetail(row.id)
    const j = detail.detail || {}
    report.value = {
      id: detail.id,
      subject_type: detail.subject_type,
      industry: detail.industry,
      scale: detail.scale,
      score: detail.score,
      summary: j.summary,
      risk_items: j.risk_items || [],
      guard_status: (j.guard || {}).status,
      disclaimer: j.disclaimer,
      created_at: detail.created_at
    }
  } catch {
    // 拦截器已提示
  }
}

onMounted(loadHistory)
</script>

<style scoped>
.comp-grid {
  display: grid;
  grid-template-columns: 420px minmax(0, 1fr);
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

.questions {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.q-title {
  margin: 0 0 7px;
  font-size: 13px;
  color: #303133;
  line-height: 1.6;
}

.check-btn {
  width: 100%;
  margin-top: 20px;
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
  max-height: 300px;
  overflow-y: auto;
}

.hist-item {
  padding: 10px;
  border-radius: 6px;
  cursor: pointer;
}

.hist-item:hover {
  background: #f5f7fa;
}

.hist-item.active {
  background: #eef3ff;
}

.hist-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  color: #303133;
}

.score {
  font-weight: 600;
}

.score.good {
  color: #67c23a;
}

.score.warn {
  color: #e6a23c;
}

.score.bad {
  color: #f56c6c;
}

.hist-meta {
  margin-top: 4px;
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

.score-head {
  display: flex;
  align-items: center;
  gap: 24px;
  padding-bottom: 18px;
  border-bottom: 1px solid #f0f2f5;
}

.score-ring {
  width: 108px;
  height: 108px;
  border-radius: 50%;
  display: flex;
  align-items: baseline;
  justify-content: center;
  gap: 2px;
  flex: none;
  border: 6px solid #dcdfe6;
}

.score-ring.good {
  border-color: #b3e19d;
  background: #f0f9eb;
}

.score-ring.warn {
  border-color: #f5dab1;
  background: #fdf6ec;
}

.score-ring.bad {
  border-color: #fab6b6;
  background: #fef0f0;
}

.score-num {
  font-size: 36px;
  font-weight: 700;
  line-height: 108px;
  color: #1f2d3d;
}

.score-unit {
  font-size: 13px;
  color: #909399;
  line-height: 108px;
}

.score-info h3 {
  margin: 0 0 6px;
  font-size: 17px;
}

.score-info p {
  margin: 0 0 4px;
}

.rule {
  margin-top: 6px !important;
  color: #a8abb2;
  font-size: 12px;
}

.mb {
  margin-top: 18px;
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

.risks {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.risk {
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 14px 16px;
}

.risk-head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.risk-name {
  font-size: 14px;
  font-weight: 600;
  color: #303133;
  line-height: 1.5;
}

.risk-suggest {
  margin: 10px 0 0;
  font-size: 13px;
  line-height: 1.85;
  color: #3f6b2b;
  background: #f0f9eb;
  border-radius: 6px;
  padding: 10px 12px;
  white-space: pre-wrap;
}

.evs {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ev {
  font-size: 12px;
  line-height: 1.7;
  color: #606266;
  border-left: 3px solid #dbe4ff;
  padding-left: 10px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.ev-law {
  color: #1e5eff;
  font-weight: 600;
}

.ev-text {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.no-ev {
  margin: 10px 0 0;
}

.disclaimer {
  margin: 24px 0 0;
  padding-top: 12px;
  border-top: 1px dashed #ebeef5;
  font-size: 12px;
  color: #a8abb2;
  line-height: 1.7;
}

@media (max-width: 1200px) {
  .comp-grid {
    grid-template-columns: 1fr;
  }
}
</style>
