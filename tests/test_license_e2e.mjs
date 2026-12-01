import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const BASE = 'http://localhost:8000'
const browser = await chromium.launch({ headless: true })
let passed = 0
async function scenario(name, run) {
  const context = await browser.newContext()
  const page = await context.newPage()
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  try {
    await run(page)
    assert.deepEqual(errors, [], '页面不应出现 JavaScript 异常')
    passed++
    console.log(`✓ ${name}`)
  } finally {
    await context.close()
  }
}
const reply = (route, data, status = 200) => route.fulfill({
  status, contentType: 'application/json', body: JSON.stringify(data),
})

try {
  await scenario('网络恢复后可手动重新检查授权', async page => {
    let online = false
    await page.route('**/api/license/status', route => online
      ? reply(route, { activated: true, local: true }) : route.abort('failed'))
    await page.goto(`${BASE}/login`)
    await page.getByRole('heading', { name: '暂时无法查询授权状态' }).waitFor()
    online = true
    await page.getByRole('button', { name: '重新检查' }).click()
    await page.waitForURL(`${BASE}/login`)
    await page.getByRole('button', { name: '进入系统' }).waitFor()
  })

  await scenario('教师完成激活后学生等待页自动进入登录', async page => {
    let activated = false
    await page.route('**/api/license/status', route => reply(route, { activated, local: false }))
    await page.goto(`${BASE}/login`)
    await page.getByRole('heading', { name: '系统尚未激活' }).waitFor()
    activated = true
    await page.waitForURL(`${BASE}/login`, { timeout: 12000 })
    await page.getByRole('button', { name: '进入系统' }).waitFor()
  })

  await scenario('本机序列码格式化、名额错误和重试激活', async page => {
    let activated = false, attempts = 0
    const serial = 'EXAM-0123-4567-89AB-CDEF-0123-4567-89AB-CDEF'
    await page.route('**/api/license/status', route => reply(route, { activated, local: true }))
    await page.route('**/api/license/activate', route => {
      assert.equal(route.request().postDataJSON().serial, serial)
      attempts++
      if (attempts === 1) return reply(route, { detail: '该序列码的设备名额已满，请联系授权管理员' }, 409)
      activated = true
      return reply(route, { activated: true, customer: '浏览器测试学校' })
    })
    await page.goto(`${BASE}/login`)
    await page.getByRole('heading', { name: '系统激活', exact: true }).waitFor()
    const field = page.getByPlaceholder('EXAM-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX')
    await field.fill('exam 0123 4567 89ab cdef 0123 4567 89ab cdef')
    await page.getByRole('button', { name: '激活并进入' }).click()
    await page.getByText('该序列码的设备名额已满，请联系授权管理员', { exact: true }).waitFor()
    assert.equal(new URL(page.url()).pathname, '/activate')
    assert.equal(await field.inputValue(), serial)
    await page.getByRole('button', { name: '激活并进入' }).click()
    await page.waitForURL(`${BASE}/login`)
    assert.equal(attempts, 2)
  })
  console.log(`授权页面浏览器测试 ${passed}/${passed} 通过`)
} finally {
  await browser.close()
}
