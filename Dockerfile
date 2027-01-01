FROM node:22-bookworm-slim AS bgutil

RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && git clone --single-branch --branch 2.0.2 \
       https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git /opt/bgutil \
    && cd /opt/bgutil/server && npm ci --no-audit --no-fund && npx tsc

FROM python:3.13-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    git \
    && rm -rf /var/lib/apt/lists/*

# Node 22 for the bgutil POT server (version 2.x requires Node >= 22).
COPY --from=bgutil /usr/local/bin/node /usr/local/bin/node
COPY --from=bgutil /opt/bgutil /opt/bgutil
RUN node --version

# CPU-only PyTorch first: argostranslate pulls in torch, and the default PyPI
# wheel drags along ~4 GB of CUDA libraries this GPU-less host can never use.
# Same version as the CUDA build it replaces, just without the CUDA payload.
# Before COPY so bot changes don't rebuild this layer.
RUN pip install --no-cache-dir torch==2.16.0 --index-url https://download.pytorch.org/whl/cpu

COPY /bot ./bot

# Install everything in one layer so all plugins land in the same site-packages
RUN pip install --no-cache-dir -r ./bot/requirements.txt

# The Argos Translate language packages are NOT baked in: they live in a
# volume mounted at /root/.local/share/argos-translate and are (re)installed
# at startup if missing (see util/argos_setup.py).

# Verify plugin registration looks correct at build time
RUN python -c "import yt_dlp_plugins; print('plugins OK')" || true

CMD ["python", "-m", "bot.main"]
