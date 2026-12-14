<template>
  <div class="reg-page">
    <div class="card">
      <h2>注册账号</h2>
      <p class="tip">个人用户可直接使用；企业用户需填写企业名称</p>

      <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
        <el-form-item label="账号类型" prop="role">
          <el-radio-group v-model="form.role">
            <el-radio-button value="INDIVIDUAL">个人用户</el-radio-button>
            <el-radio-button value="ENTERPRISE">企业用户</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <el-form-item label="用户名" prop="username">
          <el-input v-model="form.username" placeholder="3-50 位，字母、数字或下划线" size="large" clearable />
        </el-form-item>

        <el-form-item v-if="form.role === 'ENTERPRISE'" label="企业名称" prop="company_name">
          <el-input v-model="form.company_name" placeholder="营业执照上的企业全称" size="large" clearable />
        </el-form-item>

        <el-form-item label="姓名" prop="real_name">
          <el-input v-model="form.real_name" placeholder="选填" size="large" clearable />
        </el-form-item>

        <el-form-item label="密码" prop="password">
          <el-input
            v-model="form.password"
            type="password"
            placeholder="至少 8 位，需同时包含字母与数字"
            size="large"
            show-password
          />
        </el-form-item>

        <el-form-item label="确认密码" prop="confirm">
          <el-input
            v-model="form.confirm"
            type="password"
            placeholder="再次输入密码"
            size="large"
            show-password
          />
        </el-form-item>

        <el-button type="primary" size="large" class="submit" :loading="loading" @click="onSubmit">
          注册并登录
        </el-button>
      </el-form>

      <div class="foot">
        已有账号？<router-link to="/login" class="link">返回登录</router-link>
      </div>
    </div>
  </div>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { login, register } from '@/api/auth'
import { useUserStore } from '@/stores/user'

const router = useRouter()
const userStore = useUserStore()

const formRef = ref()
const loading = ref(false)
const form = reactive({
  role: 'INDIVIDUAL',
  username: '',
  company_name: '',
  real_name: '',
  password: '',
  confirm: ''
})

// 与后端 RegisterRequest 的校验保持一致，避免提交后才报错
const rules = {
  username: [
    { required: true, message: '请输入用户名', trigger: 'blur' },
    { min: 3, max: 50, message: '长度需在 3-50 位之间', trigger: 'blur' },
    {
      pattern: /^[A-Za-z0-9_]+$/,
      message: '只能包含字母、数字与下划线',
      trigger: 'blur'
    }
  ],
  company_name: [
    {
      validator: (_rule, value, callback) => {
        if (form.role === 'ENTERPRISE' && !value?.trim()) callback(new Error('企业用户须填写企业名称'))
        else callback()
      },
      trigger: 'blur'
    }
  ],
  password: [
    { required: true, message: '请输入密码', trigger: 'blur' },
    { min: 8, max: 64, message: '长度需在 8-64 位之间', trigger: 'blur' },
    {
      validator: (_rule, value, callback) => {
        const ok = /[A-Za-z]/.test(value || '') && /\d/.test(value || '')
        callback(ok ? undefined : new Error('需同时包含字母与数字'))
      },
      trigger: 'blur'
    }
  ],
  confirm: [
    { required: true, message: '请再次输入密码', trigger: 'blur' },
    {
      validator: (_rule, value, callback) => {
        callback(value === form.password ? undefined : new Error('两次输入的密码不一致'))
      },
      trigger: 'blur'
    }
  ]
}

async function onSubmit() {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return

  loading.value = true
  try {
    await register({
      username: form.username.trim(),
      password: form.password,
      real_name: form.real_name.trim() || null,
      role: form.role,
      company_name: form.role === 'ENTERPRISE' ? form.company_name.trim() : null
    })
    // 注册成功后直接登录，少一次手动输入
    const data = await login({ username: form.username.trim(), password: form.password })
    userStore.setLogin(data)
    ElMessage.success('注册成功')
    router.replace('/dashboard')
  } catch {
    // 错误提示由拦截器统一处理
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.reg-page {
  min-height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 40px 20px;
  background: #f4f6f9;
}
.card {
  width: 100%;
  max-width: 440px;
  background: #fff;
  border-radius: 10px;
  padding: 32px;
  box-shadow: 0 4px 20px rgba(16, 24, 40, 0.08);
}
.card h2 {
  margin: 0 0 6px;
  font-size: 22px;
}
.tip {
  color: #909399;
  font-size: 13px;
  margin: 0 0 22px;
}
.submit {
  width: 100%;
  margin-top: 4px;
}
.foot {
  margin-top: 18px;
  text-align: center;
  font-size: 13px;
  color: #909399;
}
.link {
  color: #1e5eff;
  margin-left: 4px;
}
</style>
