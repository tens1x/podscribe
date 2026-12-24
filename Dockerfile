FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/data
RUN apt-get update && apt-get install -y --no-install-recommends fonts-wqy-zenhei ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --home-dir /data podscribe \
    && install -d -m 0700 -o podscribe /data /data/.podscribe
WORKDIR /app
COPY pyproject.toml ./
COPY podscribe ./podscribe
RUN python -m pip install --no-cache-dir ".[bot]" \
    && test -r /usr/share/fonts/truetype/wqy/wqy-zenhei.ttc \
    && podscribe-bot --help
USER 10001
CMD ["podscribe-bot"]
