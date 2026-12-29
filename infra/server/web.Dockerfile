# The web app, and the proxy in front of everything (ADR 0016, Phase 12, Part I).
#
#   docker build -f infra/server/web.Dockerfile -t fieldops-web .        in the folder of the repository
#
# It is started in two ways: `publish` puts the pages into a volume and ends, and `proxy` keeps
# running and gives them out.

FROM node:24.24.0-bookworm-slim AS build
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=secret,id=ca,target=/run/ca.pem \
    if [ -s /run/ca.pem ]; then export NODE_EXTRA_CA_CERTS=/run/ca.pem; fi; \
    npm ci --no-audit --no-fund
COPY frontend/index.html frontend/tsconfig*.json frontend/vite.config.ts ./
COPY frontend/public ./public
COPY frontend/src ./src
RUN npm run build && ! grep -rq "local-sign-in" dist

FROM nginx:1.30.9-alpine
RUN set -eu; \
    # Whatever the image brings and nobody here uses.
    rm -rf /docker-entrypoint.d /docker-entrypoint.sh /usr/share/nginx/html /etc/nginx/conf.d; \
    install -d -o nginx -g nginx -m 0755 /srv/web; \
    install -d -o nginx -g nginx -m 0700 /srv/certificates /var/cache/nginx
COPY --from=build /build/dist /usr/share/fieldops/web
COPY infra/server/web/nginx.conf infra/server/web/certificate.*.conf /etc/fieldops/
COPY --chmod=0755 infra/server/web/publish infra/server/web/proxy /usr/local/bin/
USER nginx
ENTRYPOINT []
ARG VERSION=unknown
ENV APP_VERSION=$VERSION
LABEL org.opencontainers.image.version=$VERSION
STOPSIGNAL SIGQUIT
CMD ["proxy"]
