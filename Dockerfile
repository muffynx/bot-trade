FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin bot \
 && mkdir -p /data && chown bot:bot /data

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot ./bot

USER bot
VOLUME ["/data"]

# Unhealthy if the main loop has not written a heartbeat for 5 minutes
HEALTHCHECK --interval=60s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import time,sys;sys.exit(0 if time.time()-int(open('/data/heartbeat').read())<300 else 1)"

CMD ["python", "-m", "bot.main"]
