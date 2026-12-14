<template>
  <div class="page-card uc">
    <el-icon class="uc-icon"><Tools /></el-icon>
    <h2>{{ title }}</h2>
    <p>{{ desc }}</p>
    <el-tag type="info" effect="plain">该页面在下一阶段接入</el-tag>
  </div>
</template>

<script setup>
defineProps({
  title: { type: String, default: '功能建设中' },
  desc: { type: String, default: '后端接口已就绪，页面正在开发。' }
})
</script>

<style scoped>
.uc {
  text-align: center;
  padding: 70px 24px;
}
.uc-icon {
  font-size: 42px;
  color: #c0c4cc;
  margin-bottom: 12px;
}
.uc h2 {
  font-size: 18px;
  margin: 0 0 8px;
}
.uc p {
  color: #909399;
  font-size: 13px;
  margin: 0 0 16px;
}
</style>
