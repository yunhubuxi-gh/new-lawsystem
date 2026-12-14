import request from './request'

export const listUsers = (params) => request.get('/system/users', { params })

export const updateUserStatus = (id, status) => request.patch(`/system/users/${id}/status`, { status })

export const updateUserRoles = (id, roleCodes) => request.put(`/system/users/${id}/roles`, { role_codes: roleCodes })

export const resetUserPassword = (id, password) => request.post(`/system/users/${id}/reset-password`, { password })

export const getHealth = () => request.get('/system/health')

export const getSystemInfo = () => request.get('/system/info')

export const getPerf = () => request.get('/system/perf')
