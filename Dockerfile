FROM python:3.12-slim
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
ARG TORCH_VERSION=2.11.0
ARG TORCHVISION_VERSION=0.26.0
ARG TORCHAUDIO_VERSION=2.11.0
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl ffmpeg libglib2.0-0 libgl1 libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir \
    "torch==${TORCH_VERSION}" "torchvision==${TORCHVISION_VERSION}" \
    "torchaudio==${TORCHAUDIO_VERSION}" \
    --index-url "${TORCH_INDEX_URL}"
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN mkdir -p /app/data/snapshots
ENV PYTHONUNBUFFERED=1 PORT=8878
EXPOSE 8878
HEALTHCHECK --interval=20s --timeout=5s --start-period=90s --retries=5 \
    CMD curl -fsS http://127.0.0.1:8878/ >/dev/null || exit 1
CMD ["python", "app.py"]
