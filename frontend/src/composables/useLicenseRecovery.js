import { onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useLicenseStore } from '../stores/license.js'

// Waiting pages must notice activation from another browser or teacher machine.
export function useLicenseRecovery() {
  const license = useLicenseStore()
  const router = useRouter()
  const checking = ref(false)
  let timer
  let stopped = false

  async function check() {
    if (checking.value || stopped) return
    checking.value = true
    try {
      await license.refresh()
      if (stopped) return
      if (license.activated) await router.replace('/login')
      else if (license.loaded && license.local && router.currentRoute.value.name === 'LicenseLocked') {
        await router.replace('/activate')
      }
    } finally {
      checking.value = false
    }
  }

  onMounted(() => {
    check()
    timer = setInterval(check, 5000)
  })
  onUnmounted(() => {
    stopped = true
    clearInterval(timer)
  })
  return { license, checking, check }
}
