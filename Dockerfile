FROM python:3.12-slim

WORKDIR /app

RUN useradd --uid 10001 --no-log-init --create-home --shell /usr/sbin/nologin machine \
    && mkdir -p /data \
    && chown 10001:10001 /data \
    && chmod 0700 /data

COPY --chown=root:root server.py core.py rollback.py archive_tools.py /app/
COPY --chown=root:root web /app/web
RUN chmod -R a+rX /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONSAFEPATH=1 \
    PYTHONPATH=/app

USER 10001:10001
EXPOSE 8780
STOPSIGNAL SIGTERM

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8780/health', timeout=3)"]

CMD ["python", "server.py", "--data", "/data", "--host", "0.0.0.0"]
