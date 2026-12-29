# The backend of a server (ADR 0016, Phase 12, Part I). One image for all programs: the API, the
# workers, the dispatcher, beat, the backups and the commands. `python -m app.commands.start` starts
# one of them.
#
#   docker build -f infra/server/app.Dockerfile -t fieldops-app .        in the folder of the repository
#
# Nothing here comes from the package servers of Debian: `pg_dump` is copied from the image of our
# PostgreSQL, so it always has its version.
#
# A network that signs HTTPS anew, as some companies have: --secret id=ca,src=<its certificates>

FROM python:3.13.18-slim-trixie AS packages
RUN --mount=type=secret,id=ca,target=/run/ca.pem \
    if [ -s /run/ca.pem ]; then export PIP_CERT=/run/ca.pem; fi; \
    pip install --no-cache-dir --root-user-action ignore uv==0.11.32
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/venv
WORKDIR /build
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
# Without the group "dev": no tests and no tools of developers.
RUN --mount=type=secret,id=ca,target=/run/ca.pem \
    if [ -s /run/ca.pem ]; then export SSL_CERT_FILE=/run/ca.pem; fi; \
    uv sync --locked --no-default-groups --group knowledge --no-install-project

FROM pgvector/pgvector:pg17 AS postgres
# With every library that they need, except those that belong to the system itself.
RUN set -eu; mkdir -p /out/bin /out/lib; \
    cp /usr/lib/postgresql/17/bin/pg_dump /usr/lib/postgresql/17/bin/pg_restore /out/bin/; \
    ldd /out/bin/pg_dump /out/bin/pg_restore | awk '$2 == "=>" { print $3 }' | sort -u \
      | grep -vE '/(libc|libm|libresolv|libdl|libpthread|ld-linux[^/]*)\.so' \
      | xargs -I{} cp -L {} /out/lib/

FROM python:3.13.18-slim-trixie
RUN set -eu; \
    python -m pip uninstall --yes --quiet --root-user-action ignore pip; \
    groupadd --gid 10001 fieldops; \
    useradd --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent \
      --shell /usr/sbin/nologin fieldops; \
    # A new volume gets the owner of the folder that it is mounted on.
    install -d -o 10001 -g 10001 -m 0700 /data/files /data/backups /data/models; \
    for program in pg_dump pg_restore; do \
      printf '#!/bin/sh\nLD_LIBRARY_PATH=/opt/postgresql/lib exec /opt/postgresql/bin/%s "$@"\n' \
        "$program" > "/usr/local/bin/$program"; \
      chmod 0755 "/usr/local/bin/$program"; \
    done
COPY --from=postgres /out /opt/postgresql
COPY --from=packages /app/venv /app/venv
COPY backend/alembic.ini /app/
COPY backend/migrations /app/migrations
COPY backend/app /app/app
# The last one: ONNX Runtime sends reports about its use to Microsoft otherwise. The app switches
# this off too.
ENV PATH=/app/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 ORT_DISABLE_TELEMETRY=1
RUN python -m compileall -q /app/app /app/migrations && pg_dump --version && pg_restore --version
WORKDIR /app
USER 10001:10001
ARG VERSION=unknown
ENV APP_VERSION=$VERSION
LABEL org.opencontainers.image.version=$VERSION
CMD ["python", "-m", "app.commands", "--help"]
