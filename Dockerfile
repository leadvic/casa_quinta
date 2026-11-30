# CasaQuinta: una sola imagen para el frontend/API (web) y el scraper (scheduler).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=America/Santiago \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

# Chromium para los sitios SPA (Alaluf, Morel, TocToc...). Para una imagen más liviana:
#   docker compose build --build-arg INSTALL_BROWSER=false   (y ENABLE_BROWSER=false en .env)
ARG INSTALL_BROWSER=true
RUN if [ "$INSTALL_BROWSER" = "true" ]; then \
      apt-get update && apt-get install -y --no-install-recommends libatomic1 && \
      pip install playwright==1.65.2 && playwright install --with-deps chromium && \
      rm -rf /var/lib/apt/lists/* ; \
    fi

COPY app ./app
COPY config ./config

RUN useradd --create-home --uid 10001 casaquinta && chown -R casaquinta /app
USER casaquinta

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import os,urllib.request;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8080\")}/healthz',timeout=4)" || exit 1

CMD ["python", "-m", "app", "web"]
