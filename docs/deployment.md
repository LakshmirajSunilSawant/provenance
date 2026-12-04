# Running and deploying

Everything runs locally. The [README](../README.md) has the quick start.

## Full stack with Docker Compose

```bash
docker compose up --build
```

| Service | URL | Notes |
| --- | --- | --- |
| App (API and UI) | http://localhost:8000 | Postgres store, Qdrant vectors, BGE, cross-encoder; runs the gates on start |
| Jaeger | http://localhost:16686 | OTLP traces from every pipeline stage and agent node |
| Prometheus | http://localhost:9090 | Scrapes `/metrics`; alert rules in `deploy/alerts.yml` |
| Grafana | http://localhost:3000 | `admin` / `admin`; the Provenance dashboard is provisioned from `deploy/grafana` |

The same production configuration runs outside Docker against local Postgres and Qdrant:

```bash
PROVENANCE_DB="postgresql://prov:prov@localhost:55432/provenance#schema=demo" \
PROVENANCE_VECTORS=qdrant QDRANT_URL=http://localhost:6333 \
PROVENANCE_EMBEDDINGS=bge PROVENANCE_RERANKER=cross-encoder \
python -m provenance serve
```


## Private deployment (real documents)

One instance per organisation, run by that organisation or for it. Documents never leave it.

```bash
cp deploy/auth/users.example.yaml deploy/auth/users.yaml       # the people and their roles
# .env: OIDC_ISSUER_URL, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, OAUTH2_COOKIE_SECRET, ALLOWED_EMAIL_DOMAIN, PUBLIC_URL
docker compose -f docker-compose.yml -f deploy/auth/docker-compose.auth.yml up -d
```

* **Sign-in.** oauth2-proxy signs people in with the company's identity provider (Google Workspace, Microsoft Entra ID, Okta or Keycloak) and forwards the verified email. The app runs with `PROVENANCE_AUTH=proxy`. It no longer publishes its own port, and it trusts the email header only from the proxy's fixed address (`PROVENANCE_PROXY_TRUSTED`) or with a shared secret (`PROVENANCE_PROXY_SECRET`). With neither set, the app refuses to start. People are matched to `users.yaml` by email; anyone else is refused, unless `PROVENANCE_AUTO_PROVISION=1` adds them as employees. The user switcher disappears from the UI, and only admins can list the directory. Put HTTPS in front of port 4180.
* **One server per database.** The engine works on an in-memory copy of the database, so a second server on the same database would overwrite the first one's writes. The server takes an exclusive lease (a Postgres advisory lock, or a file lock for SQLite) and refuses to start if another process holds it. Scale up, not out.
* **Uploads.** Files are read only up to `PROVENANCE_UPLOAD_MAX_BYTES` (20 MB). They are parsed in a child process that is killed after `PROVENANCE_PARSE_TIMEOUT` seconds (30); on Linux and macOS it is also capped at `PROVENANCE_PARSE_MEMORY_MB` (1024). XML with a DOCTYPE, DOCX zip bombs and PDFs over 1,000 pages are refused. Each person may upload 20 files and ask 60 questions a minute (`PROVENANCE_RATE_UPLOAD`, `PROVENANCE_RATE_ASK`). A new source may name as owners only its creator and people on their team, and may be shared only with groups the creator belongs to. Admins are exempt.
* **Audit.** Decisions and audit entries are append-only (database triggers) and hash-chained. `GET /v1/audit/verify` or `provenance audit-verify` recomputes both chains and returns their heads. To rule out a full rewrite by a database administrator, record the heads somewhere the administrator cannot write.
* **Backups.** Back up the Postgres volume (`pg_dump` nightly) and the snapshot store. Qdrant can be rebuilt from Postgres.
* **First weeks.** Treat the first conflicts as a trial: check them by hand, and use "not a conflict" freely. That feedback is the start of a real benchmark (`provenance benchmark-v2`).


## Working on the UI

The web UI is a React app in `frontend/` (Vite, TypeScript, Tailwind CSS v4, shadcn-style components, motion). The built files in `provenance/web/app` are committed, so installing the package or building the Docker image needs no Node.

```bash
cd frontend
npm install
npm run dev      # http://localhost:5173, proxies /v1 to the API on :8000
npm run build    # type-check and write provenance/web/app
```

Commit the rebuilt `provenance/web/app` with the source change: CI rebuilds the UI and fails when the committed copy differs.

The earlier single-file UI is still served at `/classic`.
