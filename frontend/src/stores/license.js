import { defineStore } from 'pinia'
import { ref } from 'vue'

export const useLicenseStore = defineStore('license', () => {
  const loaded = ref(false)
  const activated = ref(false)
  const local = ref(false)
  const customer = ref('')
  const reason = ref('')

  function apply(data) {
    activated.value = !!data.activated
    local.value = !!data.local
    customer.value = data.customer || ''
    reason.value = data.reason || ''
    loaded.value = true
  }

  async function refresh() {
    try {
      const res = await fetch('/api/license/status', { headers: { Accept: 'application/json' } })
      if (!res.ok) throw new Error('status')
      apply(await res.json())
    } catch {
      activated.value = false
      local.value = false
      customer.value = ''
      reason.value = ''
      loaded.value = true
    }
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
      const detail = data.detail
      throw new Error(typeof detail === 'string' && detail ? detail : '激活失败，请稍后重试')
    }
    apply({ activated: true, local: true, customer: data.customer || '', reason: '' })
    return data
  }

  return { loaded, activated, local, customer, reason, refresh, activate }
})
