# FraudLens: one image for laptops, servers and Hugging Face Spaces (Docker SDK).  Works on amd64 and arm64.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOST=0.0.0.0 PORT=7860 FRAUDLENS_OPEN=0 FRAUDLENS_DB=/home/app/data/fraudlens.db

# libgomp1 is required by LightGBM on slim images; curl is used by the health check
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 curl \
 && rm -rf /var/lib/apt/lists/* \
 && useradd -m -u 1000 app && mkdir -p /home/app/data && chown -R app:app /home/app

WORKDIR /home/app/fraudlens
COPY --chown=app:app requirements.txt .
RUN pip install -r requirements.txt

COPY --chown=app:app . .
USER app
EXPOSE 7860
VOLUME ["/home/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
  CMD curl -fsS "http://127.0.0.1:${PORT}/api/health" || exit 1

CMD ["python", "run.py"]
