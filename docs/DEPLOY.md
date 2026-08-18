# Deploying PropertyAudit v1.0.0

This is a single-operator tool: SQLite, an in-process job queue, no user
accounts. That shapes the whole deployment story — one container or one
service on one machine, not a cluster. Pick whichever of the three below
matches where you want it.

---

## Before anything else: the access token

The app has no login. On `127.0.0.1` that is fine — nothing else can reach it.
The moment it is bound to any other interface, anyone who finds it can start
runs against your **billable** Google API key and read every audit you have
ever produced.

So the app refuses to start unauthenticated on a non-loopback interface:

```
RuntimeError: Refusing to start: bound to 0.0.0.0 with no PROPERTYAUDIT_ACCESS_TOKEN.
```

Generate one:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Put it in `.env` as `PROPERTYAUDIT_ACCESS_TOKEN=...`. To sign in, the browser
prompts for HTTP Basic credentials: **any username**, the token as the
password. For the API, `curl -u :$TOKEN ...` or
`Authorization: Bearer $TOKEN`. `deploy/install.sh` generates one for you.

`/healthz` stays unauthenticated so container health probes work; it returns
nothing but liveness and a version string.

---

## Option A — your own machine (simplest)

```bash
git clone <repo> propertyaudit && cd propertyaudit
./deploy/install.sh        # venv, deps, UI build, generates .env + token
# add PROPERTYAUDIT_GOOGLE_MAPS_API_KEY to .env
./deploy/start.sh          # http://127.0.0.1:8000
```

No token needed while it stays on localhost. Try it on demo data first:

```bash
PROPERTYAUDIT_USE_FIXTURES=1 ./deploy/start.sh
```

Weekly automation via your own crontab:

```cron
30 6 * * 1 cd /path/to/propertyaudit/backend && ../.venv/bin/python -m app.cli weekly >> var/weekly.log 2>&1
```

---

## Option B — Docker (recommended for a VPS)

```bash
cp .env.example .env
# add PROPERTYAUDIT_GOOGLE_MAPS_API_KEY and PROPERTYAUDIT_ACCESS_TOKEN
docker compose up -d --build
```

The published port is `127.0.0.1:8000` by default, so on a VPS the app is
reachable only through an SSH tunnel until you deliberately expose it:

```bash
ssh -L 8000:127.0.0.1:8000 you@your-server     # then browse localhost:8000
```

That is the safest posture and needs no TLS. To expose it properly, put a
reverse proxy in front (below) and change the port mapping to `8000:8000`.

Add the weekly batch as a second container sharing the same volume:

```bash
docker compose --profile scheduler up -d
```

It sleeps until Monday 06:30 container time, runs every saved location, and
keeps going if one location fails. Change `SCHEDULE_DAY` / `SCHEDULE_HOUR` /
`SCHEDULE_MINUTE` in `docker-compose.yml`.

Useful commands:

```bash
docker compose logs -f app
docker compose exec app python -m app.cli runs        # recent runs
docker compose exec app python -m app.cli weekly      # batch on demand
docker compose down                                   # data survives in the volume
```

---

## Option C — systemd on a VPS (no Docker)

```bash
sudo useradd --system --create-home --home-dir /opt/propertyaudit audit
sudo -u audit git clone <repo> /opt/propertyaudit
cd /opt/propertyaudit && sudo -u audit ./deploy/install.sh

sudo cp deploy/propertyaudit.service /etc/systemd/system/
sudo cp deploy/propertyaudit-weekly.* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now propertyaudit propertyaudit-weekly.timer
```

The unit binds to `127.0.0.1` and runs with `ProtectSystem=strict`, so the only
writable path is the data directory. The timer handles the weekly batch.

### Reverse proxy + TLS (only if you want a public URL)

```nginx
server {
    listen 443 ssl;
    server_name audit.example.com;

    ssl_certificate     /etc/letsencrypt/live/audit.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/audit.example.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        # A cold cluster run can take a few minutes on a large corridor.
        proxy_read_timeout 600s;
    }
}
```

Keep `PROPERTYAUDIT_ACCESS_TOKEN` set. HTTP Basic sends the token on every
request, so TLS is not optional once the app is on the public internet.

---

## What about a PaaS (Render, Railway, Fly.io)?

It will run — the Dockerfile is standard — but read this first: those platforms
give containers **ephemeral disks**. This app keeps everything in SQLite plus a
reports directory. Without a real persistent volume attached at
`PROPERTYAUDIT_DATA_DIR`, every deploy wipes your entire audit history, all
cached Places responses (so the next run re-bills every lookup) and every saved
location.

If you go this route, attach a persistent volume and mount it at `/data`. Fly.io
volumes and Render disks both work. Free tiers that sleep idle containers will
also kill an in-flight run — the app marks interrupted runs as failed on the
next boot rather than leaving them stuck at 40%, but the run is still lost.

For a single operator, a $5 VPS with a real disk is the less annoying answer.

---

## Backups

Everything irreplaceable lives in one directory: the SQLite database (runs, raw
evidence, scores, OTA captures), `config.json` (your tuned weights and
keywords), and generated reports.

```bash
./deploy/backup.sh                    # native install -> backups/propertyaudit-<stamp>.tar.gz
```

For Docker, the same data is in the named volume:

```bash
docker run --rm -v propertyaudit_audit-data:/data -v "$PWD/backups":/backup \
    alpine tar -czf /backup/propertyaudit-$(date +%Y%m%d).tar.gz -C /data .
```

Restore by extracting the archive back over the data directory (or into the
volume) with the app stopped.

Worth backing up before you tune scoring weights — you can always re-score
stored evidence, but only if the evidence is still there.

---

## Upgrading

```bash
git pull
./deploy/install.sh        # picks up new deps, rebuilds the UI
sudo systemctl restart propertyaudit        # or: docker compose up -d --build
```

The schema is created on boot via `create_all`. v1.0.0 is the baseline; if a
later version changes a table, that release will say so and ship a migration
step. Take a backup before upgrading regardless.

---

## Post-deploy checklist

```bash
curl -fsS localhost:8000/healthz                      # {"status":"ok","version":"1.0.0"}
curl -s -o /dev/null -w '%{http_code}\n' localhost:8000/api/health    # 401 if a token is set
curl -s -u ":$TOKEN" localhost:8000/api/health        # 200, shows data_source + key status
```

Then, in the browser:

1. Confirm the banner does **not** say "synthetic fixture data" (unset
   `PROPERTYAUDIT_USE_FIXTURES` for live runs).
2. Confirm `google_api_key_configured` is true.
3. Run one small location you already know by hand and compare the tiering
   property by property before trusting it on unfamiliar ground.
4. Set the operator name and contact under Settings → Report branding; they
   appear on every PDF you send an owner.
5. Check the demand calendar dates for the current year — they ship as a
   starter set and festival dates move.
