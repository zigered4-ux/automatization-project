FROM node:22-alpine AS build
WORKDIR /app
COPY frontend/index.html frontend/app.js frontend/style.css ./
RUN node --check app.js

FROM ghcr.io/nginx/nginx-unprivileged:1.30.8-alpine-slim
USER root
RUN apk upgrade --no-cache
COPY --from=build /app /usr/share/nginx/html
COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
USER 101:101
EXPOSE 8080
