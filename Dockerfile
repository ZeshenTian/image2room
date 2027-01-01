FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    BLENDER_STUDIO_GPU=0

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-venv python3-pip curl ca-certificates git xz-utils \
    libgl1 libxi6 libxrender1 libxkbcommon0 libsm6 libxext6 \
    && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml package.json ./
COPY engine ./engine
COPY packages ./packages
COPY apps ./apps
COPY scripts ./scripts

RUN python3 -m venv .venv \
    && .venv/bin/pip install --no-cache-dir --upgrade pip setuptools \
    && .venv/bin/pip install --no-cache-dir -e ".[studio]" \
    && npm --prefix engine/node_tools ci --omit=dev --no-audit --no-fund \
    && npm --prefix apps/studio ci --no-audit --no-fund \
    && npm --prefix apps/studio run build

EXPOSE 8787
CMD [".venv/bin/image2room", "studio", "--host", "0.0.0.0", "--port", "8787"]
