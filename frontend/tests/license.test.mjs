import assert from 'node:assert/strict'
import { beforeEach, afterEach, test } from 'node:test'
import { createPinia, setActivePinia } from 'pinia'
import { createRenderer, h } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { useLicenseStore } from '../src/stores/license.js'
import { useLicenseRecovery } from '../src/composables/useLicenseRecovery.js'

const originalFetch = globalThis.fetch
const response = (activated, local = true) => ({
  ok: true, json: async () => ({ activated, local, customer: '测试学校' }),
})
const settle = () => new Promise(resolve => setImmediate(resolve))
let pinia
beforeEach(() => { pinia = createPinia(); setActivePinia(pinia) })
afterEach(() => { globalThis.fetch = originalFetch })

test('network failure stays retryable and recovers on the next query', async () => {
  const license = useLicenseStore()
  globalThis.fetch = async () => { throw new Error('offline') }
  await license.refresh()
  assert.equal(license.loaded, false)
  assert.ok(license.statusError)
  globalThis.fetch = async () => response(true)
  await license.refresh()
  assert.equal(license.activated, true)
  assert.equal(license.loaded, true)
  assert.equal(license.statusError, '')
})

test('HTTP errors and malformed responses do not become an unactivated verdict', async () => {
  const license = useLicenseStore()
  for (const result of [{ ok: false }, { ok: true, json: async () => ({}) }]) {
    globalThis.fetch = async () => result
    await license.refresh()
    assert.equal(license.loaded, false)
    assert.ok(license.statusError)
  }
})

test('concurrent status queries share a request', async () => {
  let complete, calls = 0
  globalThis.fetch = () => { calls++; return new Promise(resolve => { complete = resolve }) }
  const license = useLicenseStore()
  const first = license.refresh(), second = license.refresh()
  await Promise.resolve()
  complete(response(true))
  await Promise.all([first, second])
  assert.equal(calls, 1)
  assert.equal(license.activated, true)
})

test('a stale status response cannot overwrite successful activation', async () => {
  let complete
  globalThis.fetch = path => path.endsWith('/status')
    ? new Promise(resolve => { complete = resolve })
    : Promise.resolve(response(true))
  const license = useLicenseStore()
  const pending = license.refresh()
  await license.activate('EXAM-0123-4567-89AB-CDEF-0123-4567-89AB-CDEF')
  complete(response(false))
  await pending
  assert.equal(license.activated, true)
  assert.equal(license.statusError, '')
})

test('invalid activation responses do not unlock the application', async () => {
  globalThis.fetch = async () => ({ ok: true, json: async () => ({}) })
  const license = useLicenseStore()
  await assert.rejects(license.activate('invalid'), /激活响应异常/)
  assert.equal(license.activated, false)
})

test('an empty activation error response shows a usable message', async () => {
  globalThis.fetch = async () => ({ ok: false, json: async () => null })
  await assert.rejects(useLicenseStore().activate('invalid'), /激活失败，请稍后重试/)
})

test('hung status requests time out and allow retry', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  globalThis.fetch = (_, { signal }) => new Promise((_, reject) => {
    signal.addEventListener('abort', () => reject(new Error('aborted')))
  })
  const license = useLicenseStore()
  const pending = license.refresh()
  await Promise.resolve()
  t.mock.timers.tick(8000)
  await pending
  assert.equal(license.loaded, false)
  globalThis.fetch = async () => response(true)
  await license.refresh()
  assert.equal(license.activated, true)
})

// Mount the real recovery composable with Vue lifecycle and a memory router.
const renderer = createRenderer({
  createElement: () => ({}), createText: () => ({}), createComment: () => ({}),
  insert() {}, remove() {}, setText() {}, setElementText() {}, patchProp() {},
  parentNode: () => null, nextSibling: () => null,
})
async function waitingPage(t, path = '/license-locked') {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/license-locked', name: 'LicenseLocked', component: {} },
    { path: '/activate', name: 'Activate', component: {} },
    { path: '/login', component: {} },
  ] })
  await router.push(path)
  let recovery
  const app = renderer.createApp({ setup() { recovery = useLicenseRecovery(); return () => h('div') } })
  app.use(pinia).use(router)
  app.mount({})
  t.after(() => { if (app._container) app.unmount() })
  await settle()
  return { router, recovery, app }
}

test('student waiting page notices teacher activation and stops polling on unmount', async t => {
  t.mock.timers.enable({ apis: ['setInterval'] })
  let activated = false, calls = 0
  globalThis.fetch = async () => { calls++; return response(activated, false) }
  const { router, app } = await waitingPage(t)
  assert.equal(router.currentRoute.value.path, '/license-locked')
  activated = true
  t.mock.timers.tick(5000)
  await settle()
  assert.equal(router.currentRoute.value.path, '/login')
  app.unmount()
  const before = calls
  t.mock.timers.tick(10000)
  await settle()
  assert.equal(calls, before)
})

test('manual retry after network recovery directs the local teacher to activation', async t => {
  globalThis.fetch = async () => { throw new Error('offline') }
  const { router, recovery } = await waitingPage(t)
  assert.ok(recovery.license.statusError)
  globalThis.fetch = async () => response(false, true)
  await recovery.check()
  assert.equal(router.currentRoute.value.path, '/activate')
})

test('an activation in another teacher tab also releases the activation page', async t => {
  t.mock.timers.enable({ apis: ['setInterval'] })
  globalThis.fetch = async () => response(false)
  const { router } = await waitingPage(t, '/activate')
  globalThis.fetch = async () => response(true)
  t.mock.timers.tick(5000)
  await settle()
  assert.equal(router.currentRoute.value.path, '/login')
})
