<template>
  <div class="draft-grid">
    <!-- 左：表单 + 历史 -->
    <div class="col-left">
      <div class="page-card">
        <h3 class="page-title">生成文书初稿</h3>
        <p class="page-sub">写得越具体，初稿越可用；生成后仍需自行核对事实与金额</p>

        <el-form label-position="top">
          <el-form-item label="文书类型">
            <el-select v-model="form.doc_type" style="width: 100%">
              <el-option v-for="t in DOC_TYPES" :key="t" :label="t" :value="t" />
            </el-select>
          </el-form-item>
          <el-form-item label="标题（留空自动生成）">
            <el-input v-model="form.title" maxlength="100" placeholder="例如：民事起诉状" />
          </el-form-item>
          <el-form-item label="案情要素">
            <el-input
              v-model="form.facts"
              type="textarea"
              :rows="10"
              resize="vertical"
              maxlength="8000"
              show-word-limit
              placeholder="当事人身份、时间地点、事实经过、金额、诉求。例如：原告张某，2024 年 3 月入职某公司，月薪 8000 元，未签书面合同，2025 年 9 月被辞退，请求支付二倍工资差额及赔偿金。"
            />
          </el-form-item>
        </el-form>

        <el-button type="primary" size="large" class="gen-btn" :loading="generating" @click="onGenerate">
          {{ generating ? '正在生成…' : '生成初稿' }}
        </el-button>
        <p class="hint">生成通常需要 20–40 秒。</p>
      </div>

      <div class="page-card history">
        <div class="hist-head">
          <h4>历史草稿</h4>
          <el-button link type="primary" @click="loadHistory">刷新</el-button>
        </div>
        <ul v-loading="histLoading" class="hist-list">
          <li
            v-for="d in history"
            :key="d.id"
            :class="['hist-item', { active: doc?.id === d.id }]"
            @click="openHistory(d)"
          >
            <div class="hist-title">{{ d.title || d.doc_type }}</div>
            <div class="hist-meta">
              <span class="badge">{{ d.doc_type }}</span>
              <span class="dim">{{ shortTime(d.created_at) }}</span>
            </div>
          </li>
          <li v-if="!histLoading && !history.length" class="empty">还没有生成过文书</li>
        </ul>
      </div>
    </div>

    <!-- 右：预览 -->
    <div class="col-right">
      <div v-if="generating" class="page-card state">
        <el-icon class="is-loading spin"><Loading /></el-icon>
        <p>正在按文书格式组织正文并标注法条…</p>
      </div>

      <template v-else-if="doc">
        <div class="page-card">
          <div class="doc-head">
            <div>
              <h3 class="page-title">{{ doc.title || doc.doc_type }}</h3>
              <p class="page-sub">
                <el-tag size="small" effect="light">{{ doc.doc_type }}</el-tag>
                <span class="dim meta-time">{{ shortTime(doc.created_at) }}</span>
              </p>
            </div>
            <div class="doc-actions">
              <el-button plain @click="copyBody">复制正文</el-button>
              <el-button type="primary" plain :loading="exporting" @click="onExport">导出 docx</el-button>
            </div>
          </div>

          <el-alert
            v-if="doc.guard_status && doc.guard_status !== 'PASSED'"
            :title="`引用校验未通过${doc.guard_message ? '：' + doc.guard_message : ''}，请核对法条与事实`"
            type="warning"
            :closable="false"
            show-icon
            class="mb"
          />

          <div class="paper">{{ doc.body }}</div>

          <section v-if="doc.clause_notes?.length" class="block">
            <h5>法条注释</h5>
            <div class="notes">
              <div v-for="(n, i) in doc.clause_notes" :key="i" class="note">
                <p class="note-clause">{{ n.clause_text }}</p>
                <p class="note-text">{{ n.note }}</p>
                <div v-if="n.evidences?.length" class="evs">
                  <span v-for="(ev, j) in n.evidences.slice(0, 3)" :key="j" class="ev">
                    {{ ev.law_name }}·{{ ev.article_no }}
                  </span>
                </div>
              </div>
            </div>
          </section>
          <section v-else-if="fromHistory" class="block">
            <h5>法条注释</h5>
            <p class="dim">历史草稿只保存正文，法条注释在生成初稿时展示。</p>
          </section>

          <section v-if="doc.fill_hints?.length" class="block">
            <h5>待补充要素</h5>
            <ul class="hints">
              <li v-for="(h, i) in doc.fill_hints" :key="i">{{ h }}</li>
            </ul>
          </section>

          <p class="disclaimer">{{ doc.disclaimer || '文书为系统生成的初稿，事实与金额需自行核对，正式提交前建议由律师审阅。' }}</p>
        </div>
      </template>

      <div v-else class="page-card state">
        <el-empty description="填写案情后生成初稿，右侧会显示正文与法条注释" />
      </div>
    </div>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { draftDetail, draftExport, draftGenerate, draftList } from '@/api/assist'

const DOC_TYPES = ['起诉状', '答辩状', '劳动仲裁申请书', '律师函', '借条', '上诉状', '申请书']

const form = reactive({ doc_type: '起诉状', title: '', facts: '' })
const generating = ref(false)
const exporting = ref(false)
const doc = ref(null)
const fromHistory = ref(false)

const history = ref([])
const histLoading = ref(false)

function shortTime(value) {
  if (!value) return '-'
  return String(value).replace('T', ' ').slice(0, 16)
}

async function onGenerate() {
  if (form.facts.trim().length < 10) {
    ElMessage.warning('案情要素至少 10 个字')
    return
  }
  generating.value = true
  doc.value = null
  fromHistory.value = false
  try {
    doc.value = await draftGenerate({
      doc_type: form.doc_type,
      facts: form.facts,
      title: form.title || undefined
    })
    await loadHistory()
  } catch {
    // 拦截器已提示
  } finally {
    generating.value = false
  }
}

async function loadHistory() {
  histLoading.value = true
  try {
    const res = await draftList({ page: 1, page_size: 20 })
    history.value = res?.items || []
  } catch {
    // 拦截器已提示
  } finally {
    histLoading.value = false
  }
}

async function openHistory(row) {
  try {
    doc.value = await draftDetail(row.id)
    fromHistory.value = true
  } catch {
    // 拦截器已提示
  }
}

async function copyBody() {
  if (!doc.value?.body) return
  try {
    await navigator.clipboard.writeText(doc.value.body)
    ElMessage.success('正文已复制')
  } catch {
    ElMessage.warning('浏览器不允许复制，请手动选择文本')
  }
}

async function onExport() {
  if (!doc.value) return
  exporting.value = true
  try {
    const res = await draftExport(doc.value.id)
    const blob = new Blob([res.data], {
      type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${doc.value.doc_type}_${doc.value.id}.docx`
    a.click()
    URL.revokeObjectURL(url)
    ElMessage.success('已开始下载')
  } catch {
    // 拦截器已提示
  } finally {
    exporting.value = false
  }
}

onMounted(loadHistory)
</script>

<style scoped>
.draft-grid {
  display: grid;
  grid-template-columns: 400px minmax(0, 1fr);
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

.gen-btn {
  width: 100%;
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
  max-height: 320px;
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
  font-size: 13px;
  color: #303133;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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

.doc-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
}

.meta-time {
  margin-left: 8px;
}

.doc-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.mb {
  margin-bottom: 16px;
}

.paper {
  background: #fdfdfd;
  border: 1px solid #ebeef5;
  border-radius: 6px;
  padding: 28px 32px;
  font-family: 'Songti SC', 'SimSun', 'Microsoft YaHei', serif;
  font-size: 15px;
  line-height: 2;
  color: #1a1a1a;
  white-space: pre-wrap;
  max-height: 62vh;
  overflow-y: auto;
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

.notes {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.note {
  border-left: 3px solid #dbe4ff;
  padding: 8px 12px;
  background: #fafbff;
  border-radius: 0 6px 6px 0;
}

.note-clause {
  margin: 0 0 4px;
  font-size: 13px;
  color: #606266;
  font-weight: 600;
}

.note-text {
  margin: 0;
  font-size: 13px;
  line-height: 1.8;
  color: #303133;
  white-space: pre-wrap;
}

.evs {
  margin-top: 6px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.ev {
  font-size: 12px;
  padding: 1px 7px;
  border-radius: 4px;
  background: #eef3ff;
  color: #1e5eff;
}

.hints {
  margin: 0;
  padding-left: 20px;
  font-size: 13px;
  line-height: 1.9;
  color: #606266;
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
  .draft-grid {
    grid-template-columns: 1fr;
  }
}
</style>
