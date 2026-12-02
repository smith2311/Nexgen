# Nexgen Django App (development)

This repository contains a minimal Django 4.2 application configured to run with PostgreSQL via Docker Compose.

Quick start:

1. Copy `.env.example` to `.env` and update credentials if needed.

2. Build and run with Docker Compose:

```bash
docker-compose up --build
```

3. The app will be available at http://localhost:8000

Notes:
- `docker-compose.yml` defines a `web` service and a `db` (Postgres) service.
- The `web` service runs `python manage.py migrate` then `runserver` on container start.
