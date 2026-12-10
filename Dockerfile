FROM node:22-bookworm-slim AS crm_frontend
WORKDIR /build/frontend/repair
COPY frontend/repair/package*.json ./
RUN npm ci
COPY frontend/repair/ ./
RUN npm run build:django

# Dockerfile
FROM mirror.gcr.io/library/python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Системные зависимости для psycopg2 и pillow
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libpq-dev gcc \
    libjpeg62-turbo-dev zlib1g-dev libwebp-dev \
    && rm -rf /var/lib/apt/lists/*

# Копируем зависимости
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Копируем проект
COPY . /app
COPY --from=crm_frontend /build/static/repair/react /app/static/repair/react

# Собираем статику при запуске контейнера (командой entrypoint)
RUN chmod 755 /app/docker/entrypoint.sh
CMD ["bash", "./docker/entrypoint.sh"]
