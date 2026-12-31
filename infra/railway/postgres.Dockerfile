# PostgreSQL for Railway: the usual image, with the three users of the app (ADR 0018).

FROM pgvector/pgvector:pg17
COPY infra/server/postgres/users.sql /usr/share/fieldops/users.sql
COPY --chmod=0755 infra/railway/postgres/users.sh /docker-entrypoint-initdb.d/
COPY --chmod=0755 infra/railway/postgres/start /usr/local/bin/fieldops-start
# Not the folder of the volume itself: that one has a folder "lost+found".
ENV PGDATA=/var/lib/postgresql/data/pgdata
ENTRYPOINT ["fieldops-start"]
