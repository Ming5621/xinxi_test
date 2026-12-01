<template>
  <div class="login-page">
    <div class="login-bg">
      <div class="bg-shape shape-1"></div>
      <div class="bg-shape shape-2"></div>
    </div>

    <div class="login-container">
      <div class="login-card">
        <h2>{{ license.statusError ? '暂时无法查询授权状态' : '系统尚未激活' }}</h2>
        <p class="login-subtitle">{{ license.statusError || '请联系教师在教师机上完成激活，完成后此页面会自动进入系统。' }}</p>
        <el-button type="primary" :loading="checking" @click="check">重新检查</el-button>
        <p class="paste-hint">如果这是教师机，请用启动器打开的本机地址访问，地址以 127.0.0.1 开头。</p>
      </div>
    </div>

    <CopyrightFooter class="login-footer" />
  </div>
</template>

<script setup>
import CopyrightFooter from '@/components/CopyrightFooter.vue'
import { useLicenseRecovery } from '@/composables/useLicenseRecovery'

const { license, checking, check } = useLicenseRecovery()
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

.login-container { z-index: 1; padding: 20px; }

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
  margin-bottom: 8px;
}

.login-subtitle {
  color: #374151;
  font-size: 16px;
  line-height: 1.6;
}

.paste-hint {
  margin-top: 16px;
  color: #6b7280;
  font-size: 13px;
  line-height: 1.6;
}

.login-footer {
  position: relative;
  z-index: 1;
  color: rgba(255, 255, 255, 0.75) !important;
  padding-bottom: 20px;
}
</style>
