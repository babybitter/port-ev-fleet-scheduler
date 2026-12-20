# Frontend image: the single-page application is built with Node, then served by nginx.
# nginx also proxies /api/ and /ws to the API container, so the browser talks to one origin.
FROM node:26.15.0-bookworm-slim AS build
ARG NPM_REGISTRY=https://registry.npmjs.org/
ARG PNPM_VERSION=11.13.0
ENV PNPM_HOME=/pnpm \
    PATH=/pnpm:$PATH \
    CI=true
# Node 26 no longer ships a package manager, so pnpm is installed explicitly.
RUN npm config set registry "${NPM_REGISTRY}" \
    && npm install --global "pnpm@${PNPM_VERSION}"
WORKDIR /app
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml .npmrc .nvmrc ./
COPY web/package.json web/package.json
# The preinstall hook of the root package checks the active Node against .nvmrc.
COPY infra/scripts/check-node.mjs infra/scripts/check-node.mjs
RUN --mount=type=cache,target=/root/.local/share/pnpm/store pnpm install --frozen-lockfile
COPY web web
RUN pnpm build

FROM nginx:1.30.9-alpine
# Variables substituted into the template below; NGINX_ENVSUBST_FILTER limits
# substitution to names starting with API_ so nginx's own variables are left alone.
ENV API_UPSTREAM=api:8000 API_LAB_UPSTREAM=lab:8001 \
    NGINX_ENVSUBST_FILTER=^API_
COPY infra/nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/web/dist /usr/share/nginx/html
EXPOSE 80
