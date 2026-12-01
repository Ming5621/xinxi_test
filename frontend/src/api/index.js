import axios from 'axios'
import { ElMessage } from 'element-plus'
import router from '@/router'

const api = axios.create({
  baseURL: '/api',
  timeout: 15000,
})

api.interceptors.request.use((config) => {
  const token = localStorage.getItem('token')
  if (token && !config.headers.Authorization) config.headers.Authorization = `Bearer ${token}`
  return config
})

async function redirectIfUnlicensed(data) {
  const detail = data?.detail
  if (!detail || typeof detail !== 'object' || detail.code !== 'license_required') return false
  const { useLicenseStore } = await import('@/stores/license')
  const store = useLicenseStore()
  store.loaded = false
  await store.refresh()
  router.push(store.local ? '/activate' : '/license-locked')
  ElMessage.error(detail.message || '系统未激活，请联系教师在教师机上完成激活')
  return true
}

function handleUnauthorized(error) {
  const url = error.config?.url || ''
  const isLoginRequest = ['/auth/login', '/auth/student-login', '/auth/student-password'].includes(url)
  if (isLoginRequest) {
    const msg = error.response?.data?.detail || '登录失败'
    ElMessage.error(typeof msg === 'string' ? msg : '登录失败')
    return Promise.reject(error)
  }
  import('@/stores/auth').then(({ useAuthStore }) => {
    useAuthStore().logout()
  })
  router.push('/login')
  ElMessage.error('登录已过期，请重新登录')
  return Promise.reject(error)
}

api.interceptors.response.use(
  (response) => response.data,
  async (error) => {
    if (error.response?.status === 403 && await redirectIfUnlicensed(error.response.data)) {
      return Promise.reject(error)
    }
    const msg = error.response?.data?.detail || '请求失败'
    if (error.response?.status === 401) {
      return handleUnauthorized(error)
    }
    ElMessage.error(typeof msg === 'string' ? msg : JSON.stringify(msg))
    return Promise.reject(error)
  }
)

async function downloadExport(path, params = {}, filename = 'export.xlsx') {
  const token = localStorage.getItem('token')
  const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString()
  const url = `/api/export/${path}${qs ? `?${qs}` : ''}`
  const res = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
  if (res.status === 401) {
    const { useAuthStore } = await import('@/stores/auth')
    useAuthStore().logout()
    router.push('/login')
    ElMessage.error('登录已过期，请重新登录')
    throw new Error('未授权')
  }
  if (!res.ok) {
    let data = null
    try {
      data = await res.json()
    } catch {
      data = null
    }
    if (await redirectIfUnlicensed(data)) throw new Error('系统未激活')
    const detail = typeof data?.detail === 'string' && data.detail ? data.detail : '导出失败'
    ElMessage.error(detail)
    throw new Error(detail)
  }
  const blob = await res.blob()
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = filename
  link.click()
  URL.revokeObjectURL(link.href)
}

export const authApi = {
  login: (data) => api.post('/auth/login', data),
  studentLogin: (data) => api.post('/auth/student-login', data),
  changeStudentPassword: (token, newPassword) => api.post(
    '/auth/student-password',
    { new_password: newPassword },
    { headers: { Authorization: `Bearer ${token}` } },
  ),
  studentClasses: () => api.get('/auth/student-classes'),
  me: () => api.get('/auth/me'),
}

export const classApi = {
  list: () => api.get('/classes'),
  create: (data) => api.post('/classes', data),
  createBatch: (data) => api.post('/classes/batch', data),
  update: (data) => api.put('/classes', data),
  delete: (name) => api.delete('/classes', { params: { name } }),
  deleteBatch: (names) => api.post('/classes/batch-delete', { names }),
}

export const userApi = {
  list: (params) => api.get('/users', { params }),
  create: (data) => api.post('/users', data),
  update: (id, data) => api.put(`/users/${id}`, data),
  delete: (id, force = false) => api.delete(`/users/${id}`, { params: { force } }),
  batchDelete: (userIds, force = false) => api.post('/users/batch-delete', { user_ids: userIds, force }),
  panel: (id) => api.get(`/users/${id}/panel`),
}

export const importApi = {
  students: (data) => api.post('/import/students', data, { timeout: 180000 }),
  studentsFile: (file, defaultPassword = '123456', updateExisting = false) => {
    const form = new FormData()
    form.append('file', file)
    return api.post('/import/students/file', form, {
      params: { default_password: defaultPassword, update_existing: updateExisting },
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 180000,
    })
  },
  parseQuestions: (data) => api.post('/import/questions/parse', data),
  parseQuestionsFile: (file, defaultScore = 10) => {
    const form = new FormData()
    form.append('file', file)
    return api.post(`/import/questions/file?default_score=${defaultScore}`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  teacherPackFile: (file, overwrite = false) => {
    const form = new FormData()
    form.append('file', file)
    return api.post('/import/teacher-pack/file', form, {
      params: { overwrite },
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
}

export const examApi = {
  list: () => api.get('/exams'),
  get: (id) => api.get(`/exams/${id}`),
  create: (data) => api.post('/exams', data),
  update: (id, data) => api.put(`/exams/${id}`, data),
  delete: (id) => api.delete(`/exams/${id}`),
  publish: (id) => api.post(`/exams/${id}/publish`),
  end: (id) => api.post(`/exams/${id}/end`),
  start: (id) => api.post(`/exams/${id}/start`),
  questions: (id) => api.get(`/exams/${id}/questions`),
  submit: (id, data) => api.post(`/exams/${id}/submit`, data),
  mySessions: () => api.get('/exams/sessions/my'),
  sessionDetail: (id) => api.get(`/exams/sessions/${id}`),
  examSessions: (id, className) => api.get(`/exams/${id}/sessions`, { params: { class_name: className || undefined } }),
}

export const presenceApi = {
  heartbeat: () => api.post('/presence/heartbeat'),
  students: (className) => api.get('/presence/students', { params: { class_name: className || undefined } }),
  summary: (className) => api.get('/presence/summary', { params: { class_name: className || undefined } }),
}

export const statsApi = {
  dashboard: () => api.get('/stats/dashboard'),
  exam: (id, className) => api.get(`/stats/exam/${id}`, { params: { class_name: className || undefined } }),
}

export const typingApi = {
  standards: () => api.get('/typing/standards'),
  texts: (difficulty) => api.get('/typing/texts', { params: { difficulty } }),
  submit: (data) => api.post('/typing/submit', data),
  myRecords: () => api.get('/typing/records/my'),
  records: (params) => api.get('/typing/records', { params }),
  classStats: (className) => api.get('/typing/records/stats', { params: { class_name: className || undefined } }),
  createText: (data) => api.post('/typing/texts', data),
  importTexts: (data) => api.post('/typing/texts/import', data),
  importTextsFile: (file, { title = '', difficulty = 'basic', time_limit = 120 } = {}) => {
    const form = new FormData()
    form.append('file', file)
    const qs = new URLSearchParams({
      difficulty,
      time_limit: String(time_limit),
    })
    if (title) qs.set('title', title)
    return api.post(`/typing/texts/import/file?${qs.toString()}`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  updateText: (id, data) => api.put(`/typing/texts/${id}`, data),
  deleteText: (id) => api.delete(`/typing/texts/${id}`),
  sessions: () => api.get('/typing/sessions'),
  activeSession: () => api.get('/typing/sessions/active'),
  sessionDetail: (id) => api.get(`/typing/sessions/${id}`),
  createSession: (data) => api.post('/typing/sessions', data),
  startSession: (id) => api.post(`/typing/sessions/${id}/start`),
  endSession: (id) => api.post(`/typing/sessions/${id}/end`),
}

export const exportApi = {
  examQuestions: (id, title) => downloadExport(`exams/${id}/questions`, {}, `考试题目_${title || id}.json`),
  students: (className) => downloadExport('students', { class_name: className }, `学生名单_${className || '全部'}.xlsx`),
  examResults: (examId, className, title) => downloadExport(`exams/${examId}/results`, { class_name: className }, `考试成绩_${title || examId}.xlsx`),
  typingRecords: (className) => downloadExport('typing/records', { class_name: className }, `打字成绩_${className || '全部'}.xlsx`),
  typingSession: (sessionId, title) => {
    const safe = String(title || '课堂测试').replace(/[\\/:*?"<>|]/g, '').trim() || '课堂测试'
    return downloadExport(`typing/sessions/${sessionId}`, {}, `课堂打字成绩_${safe}.xlsx`)
  },
  teacherPack: () => downloadExport('teacher-pack', {}, `教师数据.json`),
}

export default api
