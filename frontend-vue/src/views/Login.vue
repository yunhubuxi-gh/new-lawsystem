<template>
  <div class="login-page">
    <section class="intro">
      <h1>中小企业合同智能审查</h1>
      <p class="sub">上传合同，逐条给出风险等级、修改建议与法条依据</p>
      <ul class="points">
        <li><el-icon><CircleCheck /></el-icon> 条款级风险识别，高风险直接标红</li>
        <li><el-icon><CircleCheck /></el-icon> 每条结论都挂真实法条，可追溯到条文</li>
        <li><el-icon><CircleCheck /></el-icon> 防幻觉校验，没依据的结论不写进报告</li>
      </ul>
    </section>

    <section class="panel">
      <div class="form-box">
        <h2>登录</h2>
        <p class="tip">使用你的账号进入工作台</p>

        <el-form ref="formRef" :model="form" :rules="rules" label-position="top" @keyup.enter="onSubmit">
          <el-form-item label="用户名" prop="username">
            <el-input v-model="form.username" placeholder="请输入用户名" size="large" clearable />
          </el-form-item>
          <el-form-item label="密码" prop="password">
            <el-input
              v-model="form.password"
              type="password"
              placeholder="请输入密码"
              size="large"
              show-password
            />
          </el-form-item>
          <el-button type="primary" size="large" class="submit" :loading="loading" @click="onSubmit">
            登录
          </el-button>
        </el-form>

        <div class="foot">
          还没有账号？<router-link to="/register" class="link">立即注册</router-link>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { login } from '@/api/auth'
import { useUserStore } from '@/stores/user'

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()

const formRef = ref()
const loading = ref(false)
const form = reactive({ username: '', password: '' })

const rules = {
  username: [{ required: true, message: '请输入用户名', trigger: 'blur' }],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }]
}

async function onSubmit() {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return

  loading.value = true
  try {
    const data = await login({ username: form.username.trim(), password: form.password })
    userStore.setLogin(data)
    ElMessage.success(`欢迎回来，${data.user?.real_name || data.user?.username || ''}`)
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/dashboard'
    router.replace(redirect)
  } catch {
    // 具体错误已由响应拦截器提示，这里不再重复弹窗
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login-page {
  display: flex;
  height: 100%;
  background: #fff;
}
.intro {
  flex: 1.1;
  background: linear-gradient(150deg, #16233a 0%, #1e3a6e 55%, #1e5eff 130%);
  color: #fff;
  padding: 0 8vw;
  display: flex;
  flex-direction: column;
  justify-content: center;
}
.intro h1 {
  font-size: 34px;
  line-height: 1.3;
  margin: 0 0 14px;
  letter-spacing: 1px;
}
.sub {
  font-size: 15px;
  color: rgba(255, 255, 255, 0.78);
  margin: 0 0 34px;
}
.points {
  list-style: none;
  padding: 0;
  margin: 0;
}
.points li {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 14px;
  color: rgba(255, 255, 255, 0.86);
  margin-bottom: 14px;
}
.panel {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
}
.form-box {
  width: 100%;
  max-width: 360px;
}
.form-box h2 {
  font-size: 24px;
  margin: 0 0 6px;
}
.tip {
  color: #909399;
  font-size: 13px;
  margin: 0 0 26px;
}
.submit {
  width: 100%;
  margin-top: 6px;
}
.foot {
  margin-top: 20px;
  font-size: 13px;
  color: #909399;
  text-align: center;
}
.link {
  color: #1e5eff;
  margin-left: 4px;
}
@media (max-width: 900px) {
  .intro {
    display: none;
  }
}
</style>
