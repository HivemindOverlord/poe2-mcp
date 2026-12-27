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
    POE2_MCP_NO_CODE_CHECK=1 \
    # Replies then give advice that works in a container (src/answers_in_docker.py).
    POE2_MCP_CONTAINER=1

WORKDIR /app

# Dependencies first, so code changes do not reinstall them.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

RUN useradd --create-home --uid 1000 poe2 \
    && mkdir -p data cache logs \
    # An empty .env stops launch.py from copying .env.example into the image's
    # read-only /app. Configure the container with `docker run -e` instead.
    && touch .env \
    && if [ "$FETCH_DATA" = "1" ]; then python -m src.data.data_distributor; fi \
    && chown -R poe2:poe2 data cache logs \
    # Fills a mounted data folder (src/data/image_data.py). Links take no space.
    && cp -al data image_data

USER poe2

# data/ holds the game-data bundle, its version.json and the SQLite database.
# Without a mount each run starts from the data baked into the image. Mount a
# named volume at /app/data to keep the database (and data updates applied
# with POE2_MCP_AUTO_UPDATE=1) between runs.

ENTRYPOINT ["python", "launch.py"]
