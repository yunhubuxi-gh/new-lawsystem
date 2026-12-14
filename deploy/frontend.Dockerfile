# 前端镜像：Node 构建静态产物 + nginx 托管与反向代理
FROM node:20-alpine AS builder

WORKDIR /build
COPY frontend-vue/package.json frontend-vue/package-lock.json* ./
RUN npm install

COPY frontend-vue/ ./
RUN npm run build

FROM nginx:alpine
COPY --from=builder /build/dist /usr/share/nginx/html
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
