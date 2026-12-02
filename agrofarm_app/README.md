# AgroFarm DB — Інформаційна система управління фермою

Вебзастосунок на **FastAPI + PostgreSQL + Docker**.

## Локальний запуск (Docker Compose)

```bash
docker compose up -d --build
```

Відкрити у браузері: `http://localhost:8000`

## Деплой на Render.com (безкоштовно)

1. Завантажте цей репозиторій на GitHub.
2. На [render.com](https://render.com) оберіть **New → Blueprint** та підключіть репозиторій.
3. Render автоматично створить базу PostgreSQL (`agrofarm-db`) і вебсервіс (`agrofarm-app`) за файлом `render.yaml`, а застосунок при першому старті ініціалізує таблиці з `db/init.sql`.
