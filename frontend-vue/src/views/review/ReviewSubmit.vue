<template>
  <div class="submit-grid">
    <div class="page-card">
      <h3 class="page-title">提交合同</h3>
      <p class="page-sub">上传文件或直接粘贴正文，系统按条款识别风险并给出修改建议</p>

      <el-tabs v-model="mode" class="mode-tabs">
        <el-tab-pane label="上传文件" name="file">
          <el-upload
            v-model:file-list="fileList"
            drag
            :auto-upload="false"
            :limit="1"
            accept=".docx,.pdf,.txt,.md"
            :on-exceed="onExceed"
            class="uploader"
          >
            <el-icon class="upload-icon"><UploadFilled /></el-icon>
            <div class="upload-text">把合同拖到这里，或<em>点击选择</em></div>
            <div class="upload-hint">支持 docx / pdf / txt / md，单份不超过 {{ MAX_MB }}MB</div>
          </el-upload>
        </el-tab-pane>

        <el-tab-pane label="粘贴文本" name="text">
          <el-input
            v-model="text"
            type="textarea"
            :rows="15"
            resize="vertical"
            placeholder="把合同正文粘贴到这里，建议包含完整条款（含违约责任、争议解决等）"
          />
          <div class="counter">{{ text.length }} 字</div>
        </el-tab-pane>
      </el-tabs>
    </div>

    <div class="page-card side">
      <h3 class="page-title">审查设置</h3>
      <p class="page-sub">立场决定风险判定方向，同一份合同换个立场结论可能相反</p>

      <el-form label-position="top">
        <el-form-item label="我方立场">
          <el-radio-group v-model="form.our_role">
            <el-radio-button value="甲方">甲方</el-radio-button>
            <el-radio-button value="乙方">乙方</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <el-form-item label="合同类型（留空由系统识别）">
          <el-select v-model="form.doc_type" placeholder="自动识别" clearable style="width: 100%">
            <el-option v-for="t in DOC_TYPES" :key="t" :label="t" :value="t" />
          </el-select>
        </el-form-item>

        <el-form-item label="重点关注点（逗号分隔，可留空）">
          <el-input v-model="form.focus" placeholder="例如：违约金, 押金退还, 解除条件" maxlength="200" />
        </el-form-item>

        <el-form-item v-if="mode === 'text'" label="合同名称">
          <el-input v-model="form.doc_name" placeholder="留空则记为「粘贴文本」" maxlength="100" />
        </el-form-item>
      </el-form>

      <el-button
        type="primary"
        size="large"
        class="submit-btn"
        :loading="submitting"
        @click="onSubmit"
      >
        {{ submitting ? '提交中…' : '开始审查' }}
      </el-button>

      <div class="tips">
        <p>审查为异步任务，提交后可在详情页看进度。</p>
        <p>单份合同通常需要 30–60 秒，条款越多耗时越长。</p>
        <p>结果仅供辅助参考，重大合同仍建议人工复核。</p>
      </div>
    </div>
  </div>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { submitReview } from '@/api/review'

const router = useRouter()

const MAX_MB = 20
const DOC_TYPES = ['租赁合同', '买卖合同', '服务合同', '劳动用工合同', '保密协议', '借款合同', '其他']

const mode = ref('file')
const fileList = ref([])
const text = ref('')
const submitting = ref(false)

const form = reactive({
  our_role: '甲方',
  doc_type: '',
  focus: '',
  doc_name: ''
})

function onExceed(files) {
  fileList.value = []
  // 超出 limit 时用新选的替换旧的，避免只能选一次
  const file = files[0]
  if (file) fileList.value = [{ name: file.name, raw: file }]
}

async function onSubmit() {
  const file = fileList.value[0]?.raw
  if (mode.value === 'file' && !file) {
    ElMessage.warning('请先选择合同文件')
    return
  }
  if (mode.value === 'text' && text.value.trim().length < 50) {
    ElMessage.warning('合同正文太短，至少 50 字')
    return
  }

  submitting.value = true
  try {
    const res = await submitReview({
      file: mode.value === 'file' ? file : undefined,
      text: mode.value === 'text' ? text.value : '',
      our_role: form.our_role,
      focus: form.focus,
      doc_type: form.doc_type,
      doc_name: form.doc_name
    })
    ElMessage.success('已提交，正在审查')
    router.push(`/tasks/${res.task_id}`)
  } catch {
    // 拦截器已提示
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.submit-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 340px;
  gap: 18px;
  align-items: start;
}

.mode-tabs :deep(.el-tabs__header) {
  margin-bottom: 16px;
}

.uploader :deep(.el-upload-dragger) {
  padding: 36px 20px;
}

.upload-icon {
  font-size: 46px;
  color: #c0c4cc;
  margin-bottom: 10px;
}

.upload-text {
  font-size: 14px;
  color: #606266;
}

.upload-text em {
  color: var(--el-color-primary);
  font-style: normal;
}

.upload-hint {
  margin-top: 8px;
  font-size: 12px;
  color: #a8abb2;
}

.counter {
  margin-top: 6px;
  text-align: right;
  font-size: 12px;
  color: #a8abb2;
}

.side :deep(.el-form-item) {
  margin-bottom: 18px;
}

.submit-btn {
  width: 100%;
  margin-top: 4px;
}

.tips {
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid #f0f2f5;
}

.tips p {
  margin: 0 0 6px;
  font-size: 12px;
  line-height: 1.7;
  color: #909399;
}

@media (max-width: 1100px) {
  .submit-grid {
    grid-template-columns: 1fr;
  }
}
</style>
