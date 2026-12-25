# build context is services/assistant
FROM python:3.13-slim@sha256:8d9d0b8bcf6506481eae4907c18f5e3e7902e629f5f6d684f9e7c32e85e3ddf0 AS base
# uv installs exactly what uv.lock names, hashes checked, into the image's own python; a lock behind pyproject.toml fails the build
COPY --from=ghcr.io/astral-sh/uv:0.12.17@sha256:10787c682e4184e4f290de1171fd4703dc63de99221f10fe1c99002ce7fa9acc /uv /bin/uv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/usr/local UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy UV_NO_CACHE=1
WORKDIR /srv/assistant

COPY . /srv/assistant/
# wheels only, each with a hash from uv.lock, so no build backend is fetched without one
RUN uv sync --locked --no-dev --no-build && chmod +x entrypoint.sh
ENTRYPOINT ["./entrypoint.sh"]

FROM base AS dev
RUN uv sync --locked --no-build
CMD ["python", "manage.py", "runserver", "0.0.0.0:9100"]

FROM base AS prod
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin app
USER 10001:10001
# the timeout is above the longest answer: the last model call starts at 50 s and lasts 45
CMD ["gunicorn", "config.asgi:application", "-k", "config.workers.BoundedUvicornWorker", "--bind", "0.0.0.0:9100", "--timeout", "110", "--no-control-socket"]
