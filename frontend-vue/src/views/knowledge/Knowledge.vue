<template>
  <div class="page-card">
    <h3 class="page-title">法律知识库</h3>
    <p class="page-sub">法条是审查结论的唯一事实来源；向量索引可由「导入」页重建</p>

    <el-tabs v-model="tab">
      <!-- ============ 法律库 ============ -->
      <el-tab-pane label="法律库" name="laws">
        <div class="law-layout">
          <div class="law-side">
            <el-input
              v-model="lawKeyword"
              placeholder="搜索法律名称"
              clearable
              @keyup.enter="loadLaws"
              @clear="loadLaws"
            >
              <template #prefix><el-icon><Search /></el-icon></template>
            </el-input>
            <el-select v-model="lawDomain" placeholder="全部领域" clearable style="width: 100%" @change="loadLaws">
              <el-option v-for="d in DOMAINS" :key="d" :label="d" :value="d" />
            </el-select>

            <ul v-loading="lawLoading" class="law-list">
              <li
                v-for="law in laws"
                :key="law.id"
                :class="['law-item', { active: activeLaw?.id === law.id }]"
                @click="selectLaw(law)"
              >
                <div class="law-name">{{ law.law_name }}</div>
                <div class="law-meta">
                  <span class="tag">{{ law.domain }}</span>
                  <span class="dim">{{ law.article_count }} 条</span>
                </div>
              </li>
              <li v-if="!lawLoading && !laws.length" class="empty">没有匹配的法律</li>
            </ul>
          </div>

          <div class="law-main">
            <template v-if="activeLaw">
              <div class="law-head">
                <div>
                  <h4>{{ activeLaw.law_name }}</h4>
                  <p class="law-sub">
                    <el-tag size="small" :type="statusTag(activeLaw.status)" effect="light">
                      {{ activeLaw.status }}
                    </el-tag>
                    <span>{{ activeLaw.law_level }}</span>
                    <span v-if="activeLaw.promulgate_org">{{ activeLaw.promulgate_org }}</span>
                    <span v-if="activeLaw.effective_date">施行 {{ activeLaw.effective_date }}</span>
                  </p>
                </div>
                <span class="art-total">{{ activeLaw.actual_article_count || activeLaw.article_count }} 条法条</span>
              </div>

              <div v-if="activeLaw.chapters?.length" class="chapters">
                <span
                  v-for="c in activeLaw.chapters"
                  :key="c.chapter"
                  :class="['chip', { on: chapterFilter === c.chapter }]"
                  @click="toggleChapter(c.chapter)"
                >
                  {{ c.chapter }}<em>{{ c.article_count }}</em>
                </span>
              </div>

              <div class="art-toolbar">
                <el-input
                  v-model="artKeyword"
                  placeholder="按法条正文搜索"
                  clearable
                  style="width: 260px"
                  @keyup.enter="reloadArticles"
                  @clear="reloadArticles"
                >
                  <template #prefix><el-icon><Search /></el-icon></template>
                </el-input>
                <span class="dim">共 {{ artTotal }} 条</span>
              </div>

              <el-table
                v-loading="artLoading"
                :data="articles"
                size="small"
                style="width: 100%"
                @row-click="openArticle"
                row-class-name="clickable-row"
              >
                <el-table-column prop="article_no" label="条号" width="130" />
                <el-table-column prop="chapter" label="章节" width="180" show-overflow-tooltip />
                <el-table-column prop="content" label="正文" min-width="320" show-overflow-tooltip />
                <el-table-column label="字数" width="76" align="right">
                  <template #default="{ row }">{{ row.char_count }}</template>
                </el-table-column>
              </el-table>

              <div class="pager">
                <el-pagination
                  v-model:current-page="artPage"
                  v-model:page-size="artPageSize"
                  :total="artTotal"
                  :page-sizes="[20, 50, 100]"
                  layout="total, sizes, prev, pager, next"
                  background
                  small
                  @current-change="loadArticles"
                  @size-change="reloadArticles"
                />
              </div>
            </template>
            <el-empty v-else description="左侧选择一部法律查看法条" />
          </div>
        </div>
      </el-tab-pane>

      <!-- ============ 法条检索 ============ -->
      <el-tab-pane label="法条检索" name="search">
        <div class="search-bar">
          <el-input
            v-model="query"
            placeholder="用自然语言描述，例如：试用期最长可以约定多久"
            size="large"
            clearable
            @keyup.enter="doSearch"
          />
          <el-select v-model="topK" style="width: 130px" size="large">
            <el-option v-for="n in [4, 6, 10, 15]" :key="n" :label="`返回 ${n} 条`" :value="n" />
          </el-select>
          <el-button type="primary" size="large" :loading="searching" @click="doSearch">检索</el-button>
        </div>

        <div v-if="searchResult" class="search-meta">
          <span>命中 {{ searchResult.total }} 条</span>
          <span>耗时 {{ searchResult.elapsed_ms }} ms</span>
          <span>向量后端 {{ searchResult.vector_backend }}</span>
          <span v-if="searchResult.expanded_query" class="expanded">
            查询扩展：{{ searchResult.expanded_query }}
          </span>
        </div>

        <div v-loading="searching" class="hit-list">
          <div v-for="(hit, i) in searchResult?.items || []" :key="i" class="hit">
            <div class="hit-head">
              <span class="hit-law">{{ hit.law_name }}</span>
              <span class="hit-no">{{ hit.article_no }}</span>
              <span class="hit-score">{{ Number(hit.score || 0).toFixed(3) }}</span>
            </div>
            <p class="hit-chapter">{{ hit.chapter }}</p>
            <p class="hit-text">{{ hit.content }}</p>
          </div>
          <el-empty
            v-if="searchResult && !searchResult.items?.length"
            :description="searchResult.empty_reason || '没有命中法条'"
          />
        </div>
      </el-tab-pane>

      <!-- ============ 导入（仅管理员） ============ -->
      <el-tab-pane v-if="userStore.isAdmin" label="导入法律" name="import">
        <el-alert
          title="导入只写数据库，不自动重建向量索引；导入完成后点「重建索引」让新法条可被语义检索。"
          type="info"
          :closable="false"
          show-icon
          class="tip"
        />

        <el-form :model="importForm" label-width="110px" class="import-form">
          <el-form-item label="法律全称" required>
            <el-input v-model="importForm.law_name" placeholder="例如：中华人民共和国劳动合同法（不要加书名号）" />
          </el-form-item>
          <el-form-item label="简称">
            <el-input v-model="importForm.short_name" placeholder="例如：劳动合同法" />
          </el-form-item>
          <el-form-item label="领域">
            <el-select v-model="importForm.domain" style="width: 180px">
              <el-option v-for="d in DOMAINS" :key="d" :label="d" :value="d" />
            </el-select>
          </el-form-item>
          <el-form-item label="效力层级">
            <el-select v-model="importForm.law_level" style="width: 180px">
              <el-option v-for="l in LEVELS" :key="l" :label="l" :value="l" />
            </el-select>
          </el-form-item>
          <el-form-item label="状态">
            <el-select v-model="importForm.status" style="width: 180px">
              <el-option v-for="s in STATUSES" :key="s" :label="s" :value="s" />
            </el-select>
          </el-form-item>
          <el-form-item label="正文">
            <div class="import-body">
              <el-upload :auto-upload="false" :show-file-list="false" accept=".txt,.md" :on-change="readTextFile">
                <el-button plain>从 txt 文件读取</el-button>
              </el-upload>
              <span class="dim">正文需含「第X条」条号，系统按条切片</span>
            </div>
            <el-input
              v-model="importForm.content"
              type="textarea"
              :rows="12"
              resize="vertical"
              placeholder="粘贴法律全文…"
              style="margin-top: 8px"
            />
            <div class="counter">{{ importForm.content.length }} 字</div>
          </el-form-item>
          <el-form-item label="同名覆盖">
            <el-switch v-model="importForm.overwrite" />
            <span class="dim hint">开启后旧法条会被删除重建，关联的审查引用会失效</span>
          </el-form-item>
        </el-form>

        <div class="import-actions">
          <el-button type="primary" :loading="importing" @click="doImport">导入并入库</el-button>
          <el-button :loading="reindexing" @click="doReindex">重建向量索引</el-button>
        </div>
      </el-tab-pane>
    </el-tabs>

    <!-- 法条全文 -->
    <el-dialog v-model="articleDialog" title="法条详情" width="720px">
      <template v-if="articleDetail">
        <h4 class="dlg-title">{{ articleDetail.law_name }} · {{ articleDetail.article_no }}</h4>
        <p class="dim dlg-sub">
          {{ articleDetail.chapter }} · {{ articleDetail.char_count }} 字 · {{ articleDetail.status }}
        </p>
        <div class="dlg-text">{{ articleDetail.content }}</div>
        <template v-if="articleDetail.superseded_by">
          <el-divider />
          <p class="dim">已被替代为：{{ articleDetail.superseded_by.article_no }}</p>
          <div class="dlg-text">{{ articleDetail.superseded_by.content }}</div>
        </template>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useUserStore } from '@/stores/user'
import {
  getArticle,
  getLaw,
  importLaw,
  listArticles,
  listLaws,
  reindex,
  searchArticles
} from '@/api/kb'

const userStore = useUserStore()

const DOMAINS = ['民事', '劳动', '刑事', '行政', '金融', '知识产权']
const LEVELS = ['法律', '行政法规', '司法解释', '部门规章', '地方性法规']
const STATUSES = ['现行有效', '已修订', '已废止']

const tab = ref('laws')

/* ---------- 法律库 ---------- */
const laws = ref([])
const lawLoading = ref(false)
const lawKeyword = ref('')
const lawDomain = ref('')
const activeLaw = ref(null)

const articles = ref([])
const artTotal = ref(0)
const artPage = ref(1)
const artPageSize = ref(20)
const artKeyword = ref('')
const chapterFilter = ref('')
const artLoading = ref(false)

const articleDialog = ref(false)
const articleDetail = ref(null)

const statusTag = (s) => (s === '现行有效' ? 'success' : s === '已修订' ? 'warning' : 'info')

async function loadLaws() {
  lawLoading.value = true
  try {
    const res = await listLaws({
      page: 1,
      page_size: 50,
      keyword: lawKeyword.value || undefined,
      domain: lawDomain.value || undefined
    })
    laws.value = res?.items || []
    if (!activeLaw.value && laws.value.length) selectLaw(laws.value[0])
  } catch {
    // 拦截器已提示
  } finally {
    lawLoading.value = false
  }
}

async function selectLaw(law) {
  if (activeLaw.value?.id === law.id) return
  try {
    activeLaw.value = await getLaw(law.id)
    chapterFilter.value = ''
    artKeyword.value = ''
    artPage.value = 1
    await loadArticles()
  } catch {
    // 拦截器已提示
  }
}

function toggleChapter(chapter) {
  chapterFilter.value = chapterFilter.value === chapter ? '' : chapter
  reloadArticles()
}

async function loadArticles() {
  if (!activeLaw.value) return
  artLoading.value = true
  try {
    const res = await listArticles({
      law_id: activeLaw.value.id,
      page: artPage.value,
      page_size: artPageSize.value,
      keyword: artKeyword.value || undefined,
      chapter: chapterFilter.value || undefined
    })
    articles.value = res?.items || []
    artTotal.value = res?.total || 0
  } catch {
    // 拦截器已提示
  } finally {
    artLoading.value = false
  }
}

function reloadArticles() {
  artPage.value = 1
  loadArticles()
}

async function openArticle(row) {
  try {
    articleDetail.value = await getArticle(row.id)
    articleDialog.value = true
  } catch {
    // 拦截器已提示
  }
}

/* ---------- 检索 ---------- */
const query = ref('')
const topK = ref(6)
const searching = ref(false)
const searchResult = ref(null)

async function doSearch() {
  const q = query.value.trim()
  if (!q) {
    ElMessage.warning('请输入要检索的问题')
    return
  }
  searching.value = true
  try {
    searchResult.value = await searchArticles({ q, top_k: topK.value })
  } catch {
    // 拦截器已提示
  } finally {
    searching.value = false
  }
}

/* ---------- 导入 ---------- */
const importForm = reactive({
  law_name: '',
  short_name: '',
  domain: '民事',
  law_level: '法律',
  status: '现行有效',
  content: '',
  overwrite: false
})
const importing = ref(false)
const reindexing = ref(false)

function readTextFile(file) {
  const raw = file.raw
  if (!raw) return
  const reader = new FileReader()
  reader.onload = () => {
    importForm.content = String(reader.result || '')
    ElMessage.success(`已读取 ${raw.name}`)
  }
  reader.readAsText(raw, 'utf-8')
}

async function doImport() {
  if (!importForm.law_name.trim()) {
    ElMessage.warning('请填写法律全称')
    return
  }
  if (importForm.content.trim().length < 10) {
    ElMessage.warning('请粘贴或导入法律正文')
    return
  }
  importing.value = true
  try {
    const res = await importLaw({ ...importForm })
    ElMessage.success(`导入成功：${res?.article_count ?? 0} 条法条`)
    importForm.content = ''
    importForm.law_name = ''
    importForm.short_name = ''
    importForm.overwrite = false
    activeLaw.value = null
    await loadLaws()
  } catch {
    // 拦截器已提示
  } finally {
    importing.value = false
  }
}

async function doReindex() {
  reindexing.value = true
  try {
    const res = await reindex({ persist: true })
    ElMessage.success(`索引已重建${res?.count ? `，共 ${res.count} 条` : ''}`)
  } catch {
    // 拦截器已提示
  } finally {
    reindexing.value = false
  }
}

onMounted(loadLaws)
</script>

<style scoped>
.law-layout {
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
  gap: 20px;
}

.law-side {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.law-list {
  list-style: none;
  margin: 0;
  padding: 0;
  max-height: calc(100vh - 330px);
  overflow-y: auto;
  border-top: 1px solid #f0f2f5;
}

.law-item {
  padding: 10px 12px;
  border-bottom: 1px solid #f5f7fa;
  cursor: pointer;
  transition: background 0.15s;
}

.law-item:hover {
  background: #f5f7fa;
}

.law-item.active {
  background: #eef3ff;
}

.law-name {
  font-size: 13px;
  font-weight: 600;
  color: #303133;
  line-height: 1.5;
}

.law-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 4px;
}

.tag {
  font-size: 11px;
  padding: 0 5px;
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

.law-main {
  min-width: 0;
}

.law-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 12px;
}

.law-head h4 {
  margin: 0 0 6px;
  font-size: 16px;
}

.law-sub {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin: 0;
  font-size: 12px;
  color: #909399;
}

.art-total {
  font-size: 13px;
  color: #1e5eff;
  font-weight: 600;
  white-space: nowrap;
}

.chapters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 14px;
  max-height: 96px;
  overflow-y: auto;
}

.chip {
  font-size: 12px;
  padding: 4px 9px;
  border-radius: 14px;
  background: #f5f7fa;
  color: #606266;
  cursor: pointer;
  transition: all 0.15s;
}

.chip em {
  margin-left: 5px;
  font-style: normal;
  color: #a8abb2;
}

.chip:hover {
  background: #eef3ff;
}

.chip.on {
  background: #1e5eff;
  color: #fff;
}

.chip.on em {
  color: rgba(255, 255, 255, 0.8);
}

.art-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}

.search-bar {
  display: flex;
  gap: 10px;
  margin-bottom: 14px;
}

.search-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  font-size: 12px;
  color: #909399;
  margin-bottom: 12px;
}

.expanded {
  color: #1e5eff;
}

.hit-list {
  min-height: 120px;
}

.hit {
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 14px 16px;
  margin-bottom: 12px;
}

.hit-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 6px;
}

.hit-law {
  font-size: 14px;
  font-weight: 600;
  color: #1e5eff;
}

.hit-no {
  font-size: 13px;
  color: #303133;
}

.hit-score {
  margin-left: auto;
  font-size: 12px;
  color: #a8abb2;
  font-variant-numeric: tabular-nums;
}

.hit-chapter {
  margin: 0 0 8px;
  font-size: 12px;
  color: #909399;
}

.hit-text {
  margin: 0;
  font-size: 13px;
  line-height: 1.85;
  color: #303133;
  white-space: pre-wrap;
}

.tip {
  margin-bottom: 18px;
}

.import-form {
  max-width: 780px;
}

.import-body {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.counter {
  text-align: right;
  font-size: 12px;
  color: #a8abb2;
  margin-top: 4px;
}

.hint {
  margin-left: 10px;
}

.import-actions {
  display: flex;
  gap: 12px;
  margin-top: 8px;
}

.dlg-title {
  margin: 0 0 4px;
  font-size: 15px;
}

.dlg-sub {
  margin: 0 0 12px;
}

.dlg-text {
  font-size: 14px;
  line-height: 1.9;
  color: #303133;
  white-space: pre-wrap;
  background: #fafafa;
  border-radius: 6px;
  padding: 14px 16px;
  max-height: 46vh;
  overflow-y: auto;
}

:deep(.clickable-row) {
  cursor: pointer;
}

@media (max-width: 1100px) {
  .law-layout {
    grid-template-columns: 1fr;
  }

  .law-list {
    max-height: 240px;
  }
}
</style>
