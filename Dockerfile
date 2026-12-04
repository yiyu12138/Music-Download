FROM python:3.12-slim AS builder

ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10 \
    PIP_INDEX_URL=${PIP_INDEX_URL}

WORKDIR /build
COPY pyproject.toml README.md ./
COPY app ./app
RUN pip wheel --no-cache-dir --wheel-dir /wheels .

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MM_DATA_DIR=/data \
    MM_DOWNLOAD_ROOT=/vol1/1000/Music

RUN groupadd --system --gid 1000 app \
    && useradd --system --uid 1000 --gid app --home /data --shell /usr/sbin/nologin app \
    && mkdir -p /data /vol1/1000/Music /app \
    && chown -R app:app /data /vol1/1000/Music /app

WORKDIR /app
COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir /wheels/*.whl && rm -rf /wheels
COPY app ./app

USER app
EXPOSE 6696

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:6696/healthz', timeout=3)"

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "6696", "--no-access-log"]
