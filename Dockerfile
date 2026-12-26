# Same versions as mise.toml.
FROM ghcr.io/astral-sh/uv:0.13.10 AS uv
FROM python:3.14.7-slim

COPY --from=uv /uv /usr/local/bin/uv

ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    CONTABLE_ENV=production \
    CONTABLE_DB=/data/contable.db

WORKDIR /app

# Dependencies first: this layer is cached while only the code changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# create_admin.py is excluded in .dockerignore: it never exists inside the image.
COPY app ./app

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin contable \
    && mkdir -p /data && chown contable:contable /data
USER contable
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/login', timeout=4)"]

# Only reachable through the Traefik network (no published ports), so trusting forwarded headers is fine.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips=*", "--no-server-header"]
