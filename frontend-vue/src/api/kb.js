import request from './request'

export const listLaws = (params) => request.get('/kb/laws', { params })

export const getLaw = (id) => request.get(`/kb/laws/${id}`)

export const listArticles = (params) => request.get('/kb/articles', { params })

export const getArticle = (id) => request.get(`/kb/articles/${id}`)

export const searchArticles = (params) => request.get('/kb/search', { params })

export const importLaw = (data) => request.post('/kb/laws/import', data)

export const reindex = (data = {}) => request.post('/kb/reindex', data)
