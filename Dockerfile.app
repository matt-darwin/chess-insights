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
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/__init__.py backend/auth.py backend/brilliance.py backend/db.py backend/jobs.py backend/main.py ./
COPY --from=ui /ui/dist ./static
ENV STATIC_DIR=/app/static
EXPOSE 8080
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080}"]
