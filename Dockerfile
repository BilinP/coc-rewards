# Multi-arch base image: works on the arm64 NAS and on x86 PCs.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /app
COPY coc_rewards ./coc_rewards
COPY tests ./tests
RUN useradd --uid 1000 --create-home crawler && mkdir -p /data && chown crawler /data
USER crawler
VOLUME ["/data"]
CMD ["python", "-m", "coc_rewards"]
