# Redis for Railway: the usual image, with a password and the settings of a server (ADR 0018).

FROM redis:7.4-alpine
COPY --chmod=0755 infra/railway/redis/start /usr/local/bin/fieldops-start
ENTRYPOINT ["fieldops-start"]
