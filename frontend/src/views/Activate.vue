<template>
  <div class="login-page">
    <div class="login-bg">
      <div class="bg-shape shape-1"></div>
      <div class="bg-shape shape-2"></div>
    </div>

    <div class="login-container">
      <div class="login-card">
        <h2>系统激活</h2>
        <p class="login-subtitle">输入授权序列码。激活只需一次，之后断开互联网也可以组织考试。</p>
        <p v-if="license.statusError" class="form-error">{{ license.statusError }}</p>

        <el-form @submit.prevent="submit">
          <el-form-item>
            <el-input
              v-model="serial"
              placeholder="EXAM-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX"
              size="large"
              maxlength="80"
              :disabled="loading"
              @blur="onBlur"
            />
          </el-form-item>
          <el-form-item>
            <el-input
              v-model="deviceName"
              placeholder="设备名称，例如：第一教室教师机（可选）"
              size="large"
              maxlength="100"
              :disabled="loading"
            />
          </el-form-item>
          <p v-if="error" class="form-error">{{ error }}</p>
          <el-button type="primary" size="large" native-type="submit" :loading="loading" class="login-btn">
            激活并进入
          </el-button>
        </el-form>
        <p class="paste-hint">序列码可以整段粘贴，不需要逐段输入。</p>
      </div>
    </div>

    <CopyrightFooter class="login-footer" />
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useLicenseRecovery } from '@/composables/useLicenseRecovery'
import CopyrightFooter from '@/components/CopyrightFooter.vue'

const router = useRouter()
const { license } = useLicenseRecovery()
const serial = ref('')
const deviceName = ref('')
const loading = ref(false)
const error = ref('')

function formatSerial(value) {
  const compact = value.toUpperCase().replace(/[\s-]/g, '')
  const body = compact.startsWith('EXAM') ? compact.slice(4) : compact
  if (!/^[0-9A-F]{32}$/.test(body)) return value
  return `EXAM-${body.match(/.{4}/g).join('-')}`
}

function onBlur() {
  serial.value = formatSerial(serial.value.trim())
}

async function submit() {
  if (loading.value) return
  error.value = ''
  serial.value = formatSerial(serial.value.trim())
  if (!serial.value) {
    error.value = '请输入序列码'
    return
  }
  loading.value = true
  try {
    await license.activate(serial.value, deviceName.value.trim())
    router.replace('/login')
  } catch (err) {
    error.value = err.message || '激活失败，请稍后重试'
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  if (license.reason && license.reason !== '系统尚未激活') error.value = license.reason
})
</script>

<style scoped>
.login-page {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  position: relative;
  overflow: hidden;
}

.login-bg { position: absolute; inset: 0; overflow: hidden; }
.bg-shape { position: absolute; border-radius: 50%; background: rgba(255, 255, 255, 0.08); }
.shape-1 { width: 400px; height: 400px; top: -100px; right: -100px; }
.shape-2 { width: 300px; height: 300px; bottom: -80px; left: -80px; }

.login-container {
  z-index: 1;
  padding: 20px;
}

.login-card {
  background: white;
  border-radius: 20px;
  padding: 40px;
  width: 460px;
  max-width: calc(100vw - 32px);
  box-shadow: 0 20px 60px rgba(0, 0, 0, 0.2);
}

.login-card h2 {
  font-size: 24px;
  font-weight: 600;
  margin-bottom: 4px;
}

.login-subtitle {
  color: #6b7280;
  font-size: 14px;
  margin-bottom: 20px;
  line-height: 1.6;
}

.form-error {
  color: #dc2626;
  font-size: 14px;
  line-height: 1.5;
  margin: -6px 0 14px;
}

.login-btn {
  width: 100%;
  height: 44px;
  font-size: 16px;
  border-radius: 10px;
}

.paste-hint {
  margin-top: 14px;
  color: #9ca3af;
  font-size: 12px;
  text-align: center;
}

.login-footer {
  position: relative;
  z-index: 1;
  color: rgba(255, 255, 255, 0.75) !important;
  padding-bottom: 20px;
}
</style>
