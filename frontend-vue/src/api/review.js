import request from './request'

/**
 * 提交审查：后端是 Form + File，必须用 FormData，且不要手动设 Content-Type。
 * @param {{file?: File, text?: string, our_role: string, focus?: string, doc_type?: string}} payload
 */
export function submitReview({
  file,
  text = '',
  our_role = '甲方',
  focus = '',
  doc_type = '',
  doc_name = ''
}) {
  const form = new FormData()
  if (file) form.append('file', file)
  form.append('text', text)
  form.append('our_role', our_role)
  form.append('focus', focus)
  form.append('doc_type', doc_type)
  form.append('doc_name', doc_name)
  return request.post('/review/submit', form)
}

export const deleteTask = (id) => request.delete(`/review/tasks/${id}`)

export const batchSubmit = (formData) => request.post('/review/batch', formData)

export const listTasks = (params) => request.get('/review/tasks', { params })

export const getTask = (id) => request.get(`/review/tasks/${id}`)

export const getReport = (id) => request.get(`/review/tasks/${id}/report`)

export const recheckClause = (id, data) => request.post(`/review/clauses/${id}/recheck`, data)

export const exportReport = (id) =>
  request.get(`/review/tasks/${id}/export`, { responseType: 'blob' })
