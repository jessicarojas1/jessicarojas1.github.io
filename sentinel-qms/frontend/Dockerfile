# syntax=docker/dockerfile:1

# ---- Build stage ----
# base image: node:26-alpine
FROM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS build
WORKDIR /app

# Install dependencies based on lockfile when present for reproducible builds.
COPY package.json package-lock.json* ./
RUN npm ci || npm install

COPY . .
ARG VITE_API_BASE_URL=/api/v1
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN npm run build

# ---- Runtime stage ----
# base image: nginx:alpine
FROM nginx:alpine@sha256:25a0ee122bb000ec1286aa01f6dd34c8e01fb1a2c730e723398c513093cdc2c8 AS runtime

# Security fixes published after the pinned base image was built.
RUN apk upgrade --no-cache

# Run as an unprivileged user (DoD STIG / least privilege).
RUN addgroup -S sentinel && adduser -S sentinel -G sentinel

COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/dist /usr/share/nginx/html

# Make the directories nginx needs writable by the non-root user.
RUN chown -R sentinel:sentinel /usr/share/nginx/html \
    && touch /var/run/nginx.pid \
    && chown -R sentinel:sentinel /var/run/nginx.pid \
    && chown -R sentinel:sentinel /var/cache/nginx /var/log/nginx

USER sentinel
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD wget -q --spider http://127.0.0.1:8080/healthz || exit 1

CMD ["nginx", "-g", "daemon off;"]
