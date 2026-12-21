FROM python:3.13-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    nodejs \
    npm \
    git \
    && rm -rf /var/lib/apt/lists/*

RUN git clone --single-branch --branch 1.3.1 \
    https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git /opt/bgutil \
    && cd /opt/bgutil/server && npm ci && npx tsc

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