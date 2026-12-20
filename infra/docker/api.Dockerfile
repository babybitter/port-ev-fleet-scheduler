# API image.
#
# Installs `portev-api` (including `portev-worker` as a subprocess package).
# Simulation, dispatch and domain kernels are loaded only inside spawned worker
# child processes and stay out of the HTTP server parent process.
FROM ghcr.io/astral-sh/uv:0.11.7 AS uv

FROM python:3.12-slim-bookworm AS build
ARG PYPI_INDEX_URL=https://pypi.org/simple
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_DEFAULT_INDEX=${PYPI_INDEX_URL}
WORKDIR /app
COPY . .
# The download cache lives in a BuildKit cache mount: repeat builds do not download
# wheels again, and the cache is not part of the image.
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --package portev-api

FROM python:3.12-slim-bookworm
RUN useradd --create-home --uid 10001 app
WORKDIR /app
COPY --from=build --chown=app:app /app/.venv /app/.venv
COPY --from=build --chown=app:app /app/apps /app/apps
COPY --from=build --chown=app:app /app/libs /app/libs
COPY --from=build --chown=app:app /app/docs /app/docs
COPY --from=build --chown=app:app /app/uv.lock /app/uv.lock
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
USER app
EXPOSE 8000
CMD ["uvicorn", "portev.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
