# Single-service image for Cloud Run: React dashboard + FastAPI API in one container,
# so one Identity-Aware Proxy (IAP) policy protects both. Local Docker Compose keeps the
# separate backend/frontend images.
FROM node:20-alpine AS ui
WORKDIR /ui
COPY frontend/package.json ./
RUN npm install
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
# Stockfish for on-demand engine lines (best move / alternatives) in the game replay.
RUN apt-get update && \
    apt-get install -y --no-install-recommends stockfish && \
    rm -rf /var/lib/apt/lists/*
ENV STOCKFISH_PATH=/usr/games/stockfish
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/*.py ./
COPY --from=ui /ui/dist ./static
ENV STATIC_DIR=/app/static
EXPOSE 8080
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080}"]
