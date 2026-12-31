# The web app for Railway, and the proxy in front of the API (ADR 0018). Railway makes the HTTPS.
# The first half is the same as in infra/server/web.Dockerfile.
#
#   docker build -f infra/railway/web.Dockerfile -t fieldops-railway-web .    in the repository

FROM node:24.24.0-bookworm-slim AS build
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/index.html frontend/tsconfig*.json frontend/vite.config.ts ./
COPY frontend/public ./public
COPY frontend/src ./src
RUN npm run build && ! grep -rq "local-sign-in" dist

FROM nginx:1.30.9-alpine
RUN set -eu; \
    rm -rf /docker-entrypoint.d /docker-entrypoint.sh /usr/share/nginx/html /etc/nginx/conf.d; \
    install -d -o nginx -g nginx -m 0755 /srv/web; \
    install -d -o nginx -g nginx -m 0700 /var/cache/nginx
COPY --from=build /build/dist /usr/share/fieldops/web
COPY infra/railway/web/nginx.conf /etc/fieldops/
COPY --chmod=0755 infra/server/web/publish infra/railway/web/start /usr/local/bin/
USER nginx
ENTRYPOINT []
ENV APP_VERSION=railway
STOPSIGNAL SIGQUIT
CMD ["start"]
