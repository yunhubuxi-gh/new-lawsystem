import request from './request'

/** 工作台汇总：五项统计 + 最近任务 + 最近文书 */
export const dashboard = () => request.get('/assist/stats/dashboard')

export const consultAsk = (data) => request.post('/assist/consult/ask', data)
export const consultRecords = (params) => request.get('/assist/consult/records', { params })
export const consultDetail = (id) => request.get(`/assist/consult/records/${id}`)

export const draftGenerate = (data) => request.post('/assist/draft/generate', data)
export const draftList = (params) => request.get('/assist/draft/docs', { params })
export const draftDetail = (id) => request.get(`/assist/draft/docs/${id}`)
export const draftExport = (id) =>
  request.get(`/assist/draft/docs/${id}/export`, { responseType: 'blob' })

export const complianceCheck = (data) => request.post('/assist/compliance/check', data)
export const complianceList = (params) => request.get('/assist/compliance/reports', { params })
export const complianceDetail = (id) => request.get(`/assist/compliance/reports/${id}`)
