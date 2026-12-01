import { defineStore } from 'pinia'
import { ref } from 'vue'

export const useLicenseStore = defineStore('license', () => {
  const loaded = ref(false)
  const activated = ref(false)
  const local = ref(false)
  const customer = ref('')
  const reason = ref('')
  const statusError = ref('')
  let pendingRefresh = null
  let revision = 0

  function apply(data) {
    activated.value = !!data.activated
    local.value = !!data.local
    customer.value = data.customer || ''
    reason.value = data.reason || ''
    loaded.value = true
    statusError.value = ''
  }

  function refresh() {
    if (pendingRefresh) return pendingRefresh
    const startedAt = revision
    pendingRefresh = Promise.resolve().then(async () => {
      const controller = new AbortController()
      const timeout = setTimeout(() => controller.abort(), 8000)
      try {
        const res = await fetch('/api/license/status', {
          headers: { Accept: 'application/json' }, signal: controller.signal,
        })
        if (!res.ok) throw new Error('status')
        const data = await res.json()
        if (typeof data?.activated !== 'boolean' || typeof data?.local !== 'boolean') {
          throw new Error('status')
        }
        if (revision === startedAt) apply(data)
      } catch {
        if (revision === startedAt) {
          loaded.value = false
          statusError.value = '暂时无法连接教师机，请检查网络后重试'
        }
      } finally {
        clearTimeout(timeout)
        pendingRefresh = null
      }
    })
    return pendingRefresh
  }

  async function activate(serial, deviceName) {
    const res = await fetch('/api/license/activate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ serial, device_name: deviceName || '' }),
    })
    let data = {}
    try {
      data = await res.json()
    } catch {
      data = {}
    }
    if (!res.ok) {
      const detail = data?.detail
      throw new Error(typeof detail === 'string' && detail ? detail : '激活失败，请稍后重试')
    }
    if (data?.activated !== true) throw new Error('激活响应异常，请重试')
    revision++
    apply({ activated: true, local: true, customer: data.customer || '', reason: '' })
    return data
  }

  return { loaded, activated, local, customer, reason, statusError, refresh, activate }
})
