# Redis + Celery worker — how it runs and how to deploy it

## What runs where

| Container | Does | Without its `.env` key |
|---|---|---|
| `nexgen_redis` | Celery queue (DB 0) and the shared cache (DB 1), on 127.0.0.1:6380, password-protected | idles if `REDIS_PASSWORD` is missing |
| `django_app` | the website; runs `migrate` on start | — |
| `nexgen_worker` | Celery worker; runs background jobs (reconciliation uploads and exports, billing/logistics uploads, emails) | idles if `REDIS_URL` is missing — jobs then run on threads in `django_app` |

`core/background.dispatch` decides per job: the worker if Redis answers **and**
a worker replies to a 1-second ping; otherwise a thread in `django_app`. Every
reconciliation job is recorded in its database row (state, progress, result),
claimed by exactly one runner, and polled by the page — it does not matter
which of the two ran it.

## Deploy order

Run on the server, in this order. Replace `vX.Y.Z` with the new immutable tag.

```sh
# 1. Pull the new image (web and worker use the same tag).
APP_TAG=vX.Y.Z podman-compose -f docker-compose.registry.yml pull

# 2. Stop the worker first, letting a running job finish (up to 10 minutes).
#    Jobs started meanwhile run on threads in the old django_app.
podman stop -t 600 nexgen_worker

# 3. Start the new web container. It runs heal_squashed_migrations and
#    migrate before it serves a request.
APP_TAG=vX.Y.Z podman-compose -f docker-compose.registry.yml up -d --no-deps web

# 4. Start the new worker. It waits on its own until `migrate --check` is
#    clean, so it can never take a job against a half-migrated database.
APP_TAG=vX.Y.Z podman-compose -f docker-compose.registry.yml up -d --no-deps worker

# 5. Check.
podman ps --format '{{.Names}} {{.Status}}'      # redis/worker show (healthy)
podman logs --tail 20 nexgen_worker              # "celery@... ready."
```

Redis itself only needs restarting when its own settings change:
`podman-compose -f docker-compose.registry.yml up -d --no-deps redis`.

A job that was running on a thread in the old `django_app` when it stopped is
reported as failed ("The server restarted… please run it again") on the next
page load; nothing it was writing is kept (each import is one transaction).

## Housekeeping

Built export files are deleted an hour after download (or a day after they
were built) automatically. Run the full clean-up — exports plus upload stages
read but never imported — once a day:

```
0 3 * * *  podman exec django_app python manage.py recon_cleanup
```

## Logs

`django_app` and `nexgen_worker` write separate files (`NEXGEN_PROCESS`): for
example `logs/vat_pipeline.log` (web) and `logs/vat_pipeline.worker.log`
(worker). Everything also goes to each container's own `podman logs`.
