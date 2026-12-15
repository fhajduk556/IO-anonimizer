FROM nvidia/cuda:12.6.3-cudnn-runtime-ubuntu24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    NVIDIA_DRIVER_CAPABILITIES=compute,video,utility \
    ANON_DATA_DIR=/data \
    ANON_MODELS_DIR=/models \
    ANON_WORK_DIR=/dev/shm/anon \
    ANON_HTTPS=0 \
    ANON_COOKIE_SECURE=1 \
    ANON_PORT=8000

RUN apt-get update && apt-get install -y --no-install-recommends \
        python3.12 python3.12-venv python3-pip ffmpeg libsndfile1 libgl1 libglib2.0-0 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
RUN python3.12 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && pip uninstall -y onnxruntime onnxruntime-gpu \
    && pip install --no-cache-dir "onnxruntime-gpu[cuda,cudnn]>=1.20" nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10" \
    && python -m spacy download pl_core_news_sm \
    && python -m spacy download en_core_web_sm

COPY app ./app
COPY web ./web
COPY deploy ./deploy

RUN useradd -r -u 10001 anon && mkdir -p /data /models && chown anon /data /models
USER anon
EXPOSE 8000
CMD ["python", "-m", "app.main"]
