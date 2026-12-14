# syntax=docker/dockerfile:1
#
# PoE2 Build Optimizer MCP server in a container.
#
# The server speaks MCP over stdio, so MCP clients start it with
# `docker run -i --rm ...` (never -t: a TTY corrupts the JSON-RPC stream).
# See "Docker" in README.md for client configuration.
#
#   docker build -t poe2-mcp .
#   docker run -i --rm poe2-mcp

FROM python:3.12-slim

# FETCH_DATA=1 bakes the latest data-* release bundle into the image at build
# time, so the first container start does not need to download it. Set it to
# 0 for offline builds: the container then fetches the bundle on first start.
ARG FETCH_DATA=1

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    # The image has no git checkout, so launch.py's code self-update check
    # cannot run. Update by pulling or rebuilding the image instead.
    POE2_MCP_NO_CODE_CHECK=1

# The live Path of Building bridge listens on the host's 127.0.0.1, which
# inside the container is the container itself. Docker Desktop forwards
# host.docker.internal to the host's loopback.
ENV POE2_MCP_POB_HOST=host.docker.internal

WORKDIR /app

# Dependencies first, so code changes do not reinstall them. Playwright is
# left out: setup_trade_auth opens a desktop browser, which a container cannot
# show. Pass POESESSID as an environment variable instead.
COPY requirements.txt .
RUN grep -v -i '^playwright' requirements.txt > /tmp/requirements-docker.txt \
    && pip install -r /tmp/requirements-docker.txt \
    && rm /tmp/requirements-docker.txt

COPY . .

RUN useradd --create-home --uid 1000 poe2 \
    && mkdir -p data cache logs \
    # An empty .env stops launch.py from copying .env.example into the image's
    # read-only /app. Configure the container with `docker run -e` instead.
    && touch .env \
    && if [ "$FETCH_DATA" = "1" ]; then python -m src.data.data_distributor; fi \
    && chown -R poe2:poe2 data cache logs

USER poe2

# data/ holds the game-data bundle, its version.json and the SQLite database.
# Without a mount each run starts from the data baked into the image. Mount a
# named volume at /app/data to keep the database (and data updates applied
# with POE2_MCP_AUTO_UPDATE=1) between runs.

ENTRYPOINT ["python", "launch.py"]
