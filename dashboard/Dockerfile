FROM node:22-bookworm-slim AS ui
WORKDIR /ui
COPY ui/package*.json ./
RUN npm ci --no-audit --no-fund
COPY ui/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /dashboard
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
COPY webapp.py .
COPY --from=ui /ui/dist ui/dist
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PANEL_DATA=/state
USER 65534:65534
CMD ["python","-m","uvicorn","webapp:app","--host","0.0.0.0","--port","8080","--no-access-log","--no-proxy-headers"]
