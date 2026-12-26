# Base images are build args so they can come from a registry mirror.
ARG NODE_IMAGE=node:24-alpine
ARG NGINX_IMAGE=nginxinc/nginx-unprivileged:1.27-alpine

FROM ${NODE_IMAGE} AS build
# The lockfile records public registry URLs; npm swaps them for NPM_REGISTRY when it's set
# to a mirror (default replace-registry-host=npmjs).
ARG NPM_REGISTRY=https://registry.npmjs.org/
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --registry="${NPM_REGISTRY}" --no-audit --no-fund
COPY apps/web/ ./
RUN npm run build

FROM ${NGINX_IMAGE} AS runtime
COPY deploy/docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --retries=3 CMD wget -qO- http://127.0.0.1:8080/ >/dev/null || exit 1
