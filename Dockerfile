# An optional route: the same CLI in a container. The main route (git and uv) needs no Docker.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11.31 /uv /uvx /bin/

# Use the image's Python, never a downloaded one, and copy packages into the environment.
# Print output at once, so `docker compose logs` shows it.
ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install the pinned packages first, so a code change does not reinstall them.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-install-project

COPY . .
RUN uv sync --frozen

# The environment is complete, so `uv run` starts the command without a new sync. A sync at run
# time would rebuild the project, because container layers change the inode uv keys it on.
ENV UV_NO_SYNC=1

# The configuration file holds names and defaults and no key. A real .env is never copied.
RUN cp .env.example .env

# Shows that the CLI works with no key.
CMD ["uv", "run", "handover", "--help"]
