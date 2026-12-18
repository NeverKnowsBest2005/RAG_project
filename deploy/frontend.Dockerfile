
# ==========================================
# Stage 1: 构建 Vue 前端
# ==========================================
FROM node:20-alpine AS builder

WORKDIR /app

COPY frontend/package.json frontend/package-lock.json ./

RUN npm ci

COPY frontend/ ./

RUN npm run build

# ==========================================
# Stage 2: Nginx 轻量化运行环境
# ==========================================
FROM nginx:alpine-slim

# 后端代理配置
ENV BACKEND_HOST=host.docker.internal
ENV BACKEND_PORT=8000
ENV NGINX_ENVSUBST_FILTER="^BACKEND_(HOST|PORT)$"

# 前端运行时默认配置
ENV API_BASE=/
ENV KB_API_BASE=/
ENV APP_VERSION=1.0.0
ENV DEPLOY_ENV=docker

ENV ENABLE_LDAP=false
ENV ENABLE_TOTP=false
ENV ENABLE_NPC=false
ENV ENABLE_SKILL=false

# 安装轻量级 JSON 处理工具
RUN apk add --no-cache jq

# 复制前端编译产物
COPY --from=builder /app/dist/ /usr/share/nginx/html/

# 复制 Nginx 配置
COPY frontend/nginx/nginx.conf /etc/nginx/nginx.conf
COPY frontend/nginx/default.conf.template /etc/nginx/templates/default.conf.template

# 复制运行时配置生成脚本
COPY frontend/docker/40-runtime-config.sh /docker-entrypoint.d/40-runtime-config.sh

# 配置非 root 用户所需权限
RUN rm -f /etc/nginx/conf.d/default.conf \
    && mkdir -p /tmp/client_temp \
                /tmp/proxy_temp \
                /tmp/fastcgi_temp \
                /tmp/uwsgi_temp \
                /tmp/scgi_temp \
    && chown -R nginx:nginx \
                /etc/nginx/conf.d \
                /tmp/client_temp \
                /tmp/proxy_temp \
                /tmp/fastcgi_temp \
                /tmp/uwsgi_temp \
                /tmp/scgi_temp \
    && rm -f /usr/share/nginx/html/config.js \
    && ln -s /tmp/runtime-config/config.js /usr/share/nginx/html/config.js \
    && chmod 755 /docker-entrypoint.d/40-runtime-config.sh

# 保持非 root 运行
USER nginx

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]