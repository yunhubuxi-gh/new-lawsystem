<template>
  <div class="page-card">
    <h3 class="page-title">检索调试台</h3>
    <p class="page-sub">与审查链路共用同一套引擎：BM25 + 向量 + 重排融合，这里看到什么，报告里引用的就是什么</p>

    <div class="query-box">
      <el-input
        v-model="form.q"
        type="textarea"
        :rows="2"
        maxlength="200"
        show-word-limit
        placeholder="输入自然语言问题或法条关键词，例如：承租人提前退租，押金能不能不退？"
        @keydown.ctrl.enter="run"
      />
      <div class="query-ctrl">
        <div class="ctrl-left">
          <span class="ctrl-label">返回条数</span>
          <el-input-number v-model="form.topK" :min="1" :max="20" size="small" controls-position="right" />
          <span class="ctrl-label">主责领域</span>
          <el-select v-model="form.domain" placeholder="不限" clearable size="small" class="domain-sel">
            <el-option v-for="d in DOMAINS" :key="d.value" :label="d.label" :value="d.value" />
          </el-select>
        </div>
        <el-button type="primary" :loading="loading" @click="run">检索</el-button>
      </div>
    </div>

    <div class="samples">
      <span class="samples-label">示例：</span>
      <el-tag
        v-for="s in SAMPLES"
        :key="s"
        class="sample"
        size="small"
        effect="plain"
        @click="useSample(s)"
      >
        {{ s }}
      </el-tag>
    </div>

    <template v-if="result">
      <div class="summary">
        <div class="stat">
          <span class="stat-num">{{ result.total }}</span>
          <span class="stat-label">命中条数</span>
        </div>
        <div class="stat">
          <span class="stat-num">{{ result.elapsed_ms }}<i>ms</i></span>
          <span class="stat-label">检索耗时</span>
        </div>
        <div class="stat">
          <span class="stat-num small">{{ result.vector_backend }}</span>
          <span class="stat-label">向量后端</span>
        </div>
        <div class="stat wide">
          <span class="stat-num small">{{ result.expanded_query || '—' }}</span>
          <span class="stat-label">查询扩展</span>
        </div>
      </div>

      <el-alert
        v-if="!result.items.length"
        type="warning"
        :closable="false"
        show-icon
        class="empty-alert"
        :title="result.empty_reason || '未检索到相关法条，可换一种表述或降低条数要求'"
      />

      <div v-loading="loading" class="hit-list">
        <div v-for="(hit, i) in result.items" :key="i" class="hit">
          <div class="hit-head">
            <div class="hit-title">
              <span class="rank">{{ i + 1 }}</span>
              <span class="law">{{ hit.law_name }}</span>
              <span class="art">{{ hit.article_no }}</span>
            </div>
            <div class="hit-tags">
              <el-tag size="small" effect="plain" type="info">{{ hit.search_type }}</el-tag>
              <el-tag v-if="hit.status" size="small" effect="plain" :type="hit.status === '现行有效' ? 'success' : 'warning'">
                {{ hit.status }}
              </el-tag>
              <span class="score">
                <span class="score-num">{{ hit.score.toFixed(4) }}</span>
                <el-progress :percentage="scorePercent(hit.score)" :show-text="false" :stroke-width="4" class="score-bar" />
              </span>
            </div>
          </div>
          <p v-if="hit.chapter" class="hit-chapter">{{ hit.chapter }}</p>
          <p class="hit-text" v-html="highlight(hit.content)" />
        </div>
      </div>
    </template>

    <el-empty v-else description="输入问题后点击检索，可查看每一路的融合得分与命中来源" :image-size="90" />
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { searchArticles } from '@/api/kb'

const DOMAINS = [
  { value: 'civil_agent', label: '民事' },
  { value: 'labor_agent', label: '劳动' },
  { value: 'criminal_agent', label: '刑事' },
  { value: 'admin_compliance_agent', label: '行政合规' }
]

const SAMPLES = [
  '承租人提前退租，押金能不能不退',
  '试用期最长可以约定多久',
  '违约金过高可以请求调整吗',
  '公司未缴社保，员工能否解除合同'
]

const form = reactive({ q: '', topK: 6, domain: '' })
const loading = ref(false)
const result = ref(null)

function useSample(s) {
  form.q = s
  run()
}

function scorePercent(score) {
  // 重排得分是 logit，量纲不固定，按 0—10 截断只为可视化，不代表置信度
  return Math.max(4, Math.min(100, (Number(score) / 10) * 100))
}

function escapeHtml(text) {
  return String(text || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
}

/** 求 text 与 question 的最长公共子串，用来标出"这条法条为什么被命中"。 */
function longestCommon(text, question) {
  const m = question.length
  let best = { len: 0, start: 0 }
  let prev = new Array(m + 1).fill(0)
  for (let i = 1; i <= text.length; i += 1) {
    const cur = new Array(m + 1).fill(0)
    for (let j = 1; j <= m; j += 1) {
      if (text[i - 1] === question[j - 1]) {
        cur[j] = prev[j - 1] + 1
        if (cur[j] > best.len) best = { len: cur[j], start: i - cur[j] }
      }
    }
    prev = cur
  }
  return best
}

function highlight(text) {
  const raw = String(text || '')
  const q = (form.q || '').trim()
  if (!q) return escapeHtml(raw)

  const marks = new Set()
  // 中文没有空格分词：先用最长公共子串抓住主要命中区，再补 query 里的短词
  const best = longestCommon(raw, q)
  if (best.len >= 3) marks.add(raw.substr(best.start, best.len))
  q.split(/[\s，。、；：？！,.;:?!]+/).forEach((w) => {
    if (w.length >= 2 && w.length <= 4 && raw.includes(w)) marks.add(w)
  })
  if (!marks.size) return escapeHtml(raw)

  const pattern = [...marks]
    .sort((a, b) => b.length - a.length)
    .map((w) => escapeHtml(w).replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
    .join('|')
  return escapeHtml(raw).replace(new RegExp(`(${pattern})`, 'g'), '<mark>$1</mark>')
}

async function run() {
  const q = (form.q || '').trim()
  if (!q) {
    ElMessage.warning('请先输入检索内容')
    return
  }
  loading.value = true
  try {
    result.value = await searchArticles({
      q,
      top_k: form.topK,
      agent_domain: form.domain || undefined
    })
  } finally {
    loading.value = false
  }
}

// 支持从其他页面带 ?q= 跳过来直接检索，省去重复输入
const route = useRoute()
onMounted(() => {
  const q = route.query.q
  const topK = Number(route.query.top_k)
  if (typeof q === 'string' && q.trim()) {
    form.q = q.trim()
    if (topK >= 1 && topK <= 20) form.topK = topK
    run()
  }
})
</script>

<style scoped>
.query-box {
  margin-top: 16px;
}
.query-ctrl {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 10px;
  gap: 12px;
  flex-wrap: wrap;
}
.ctrl-left {
  display: flex;
  align-items: center;
  gap: 8px;
}
.ctrl-label {
  font-size: 13px;
  color: var(--el-text-color-secondary);
}
.domain-sel {
  width: 120px;
}
.samples {
  margin: 14px 0 4px;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.samples-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.sample {
  cursor: pointer;
}
.summary {
  display: flex;
  gap: 12px;
  margin: 18px 0;
  flex-wrap: wrap;
}
.stat {
  flex: 1;
  min-width: 120px;
  padding: 12px 14px;
  border-radius: 8px;
  background: var(--el-fill-color-light);
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.stat.wide {
  flex: 2;
  min-width: 220px;
}
.stat-num {
  font-size: 20px;
  font-weight: 700;
  color: var(--el-color-primary);
  word-break: break-all;
}
.stat-num i {
  font-size: 12px;
  font-style: normal;
  margin-left: 2px;
}
.stat-num.small {
  font-size: 14px;
  color: var(--el-text-color-primary);
  font-weight: 600;
}
.stat-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.empty-alert {
  margin-bottom: 12px;
}
.hit-list {
  margin-top: 8px;
}
.hit {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  padding: 14px 16px;
  margin-bottom: 12px;
  transition: border-color 0.2s;
}
.hit:hover {
  border-color: var(--el-color-primary-light-5);
}
.hit-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}
.hit-title {
  display: flex;
  align-items: center;
  gap: 8px;
}
.rank {
  width: 20px;
  height: 20px;
  line-height: 20px;
  text-align: center;
  border-radius: 50%;
  background: var(--el-color-primary);
  color: #fff;
  font-size: 11px;
}
.law {
  font-weight: 600;
  color: var(--el-text-color-primary);
}
.art {
  color: var(--el-color-primary);
  font-weight: 600;
  font-size: 13px;
}
.hit-tags {
  display: flex;
  align-items: center;
  gap: 8px;
}
.score {
  display: flex;
  align-items: center;
  gap: 6px;
}
.score-num {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  font-variant-numeric: tabular-nums;
}
.score-bar {
  width: 60px;
}
.hit-chapter {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.hit-text {
  margin: 8px 0 0;
  line-height: 1.8;
  color: var(--el-text-color-regular);
  font-size: 14px;
}
.hit-text :deep(mark) {
  background: var(--el-color-warning-light-5);
  color: inherit;
  padding: 0 1px;
  border-radius: 2px;
}
</style>
