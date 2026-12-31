# The virus scanner for Railway, with the start of a server (ADR 0018). It needs no volume: the image
# has signatures, and it gets the new ones after each start.

FROM clamav/clamav:1.5.5
COPY infra/server/clamav/start /start
USER 100:101
ENTRYPOINT ["sh", "/start"]
