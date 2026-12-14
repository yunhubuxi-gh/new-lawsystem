import request from './request'

export const login = (data) => request.post('/auth/login', data)

export const register = (data) => request.post('/auth/register', data)

export const refresh = (refreshToken) => request.post('/auth/refresh', { refresh_token: refreshToken })

export const logout = () => request.post('/auth/logout')

export const me = () => request.get('/auth/me')

export const updateProfile = (data) => request.put('/auth/profile', data)

export const changePassword = (data) => request.put('/auth/password', data)
