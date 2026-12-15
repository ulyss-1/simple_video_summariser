# Staging runbook (#427)

Staging is a second, fully separate Compose project, `ytdigest-staging`, with
its own hostname, tunnel, credentials, Access policy and data. It runs a release
candidate before the same tag is deployed to production. It can never touch
prod's containers, volumes, tunnel or data, because a Compose project owns its
containers, networks and volumes by name (`ytdigest-staging_pgdata`,
`_audio`, `_whisper-models`) and shares nothing with `ytdigest`.

## Decisions (owner, 2026-12-15, #427)

1. **Where.** The owner's WSL machine, next to `ytdigest-dev`, started from
   `compose.yml` only (no dev overlay) with its own env file. See "Where it
   runs" below: the same Docker daemon may also run the owner's `ytdigest`
   stack. `ops/host/preflight.sh` does not know staging and is not changed for
   it.
2. **On-demand.** Started by hand for a release check, stopped afterwards. No
   standing stack, no standing tunnel.
3. **Hostname and tunnel.** `staging-ytdigest.devopsdojo.click`, with its own
   new tunnel named for staging. The owner creates the tunnel, DNS route and
   Access app. Agents never do.
4. **Access.** Mode `email`: one Allow policy with exact emails, same rule as
   prod (#408). No Everyone, domain or Bypass policy. The email list lives only
   in the Cloudflare dashboard, never in git.
5. **Data.** Empty database, then a few hand-submitted videos and one tiny
   channel. Never a copy of prod data.
6. **Summarizer and spend.** `SUMMARIZER=free` or `ollama`. No Anthropic key.
7. **Release flow.** Staging runs the release candidate before its `v*` tag
   goes to prod. Deploys to staging are by hand only; staging does not track
   `master`.
8. **Backups.** None. The data is disposable. `ops/host/pg-backup.sh` treats
   only the project `ytdigest` as prod and the restore drill accepts only
   `ytdigest-drill-*`, so neither acts on `ytdigest-staging`, and neither is
   changed for it.

## What keeps staging apart

- **Project name.** Every command below passes `-p ytdigest-staging` and
  `-f compose.yml` explicitly. `compose.yml` says `name: ytdigest`; `-p` (and
  `COMPOSE_PROJECT_NAME` in the env file) rank above it. A bare
  `docker compose up` without `-p` would start project `ytdigest`, so never
  type one in the staging checkout.
- **Compose files.** Only `compose.yml`, plus `compose.tunnel.yml` when the
  tunnel is used. Never `compose.override.yml` (the dev overlay), and never run
  bare compose in a directory that has one: it is merged automatically.
- **Env file.** `.env.staging` (template: `.env.staging.example`), passed with
  `--env-file .env.staging`. Compose then does not read the default `.env`, so
  staging cannot inherit dev's values.
- **Port.** `WEB_HOST_PORT=8081`, loopback only. Two stacks on one machine
  need different ports.
- **Image names.** `compose.yml` tags the three built images
  `ytdigest-{backend,whisper,web}:${IMAGE_TAG:-latest}`. Staging sets
  `IMAGE_TAG=staging-<candidate>` (never `latest`, never a bare `vX.Y.Z`).
  Image names are per Docker daemon, not per project, so on a shared daemon the
  per-release `IMAGE_TAG` names are what keep a staging build from retagging
  the `:latest` (or `vX.Y.Z`) images that another stack's containers were
  created from. The one exception is the build-only `deps` service, which is
  always `ytdigest-deps:latest` (`IMAGE_TAG` does not apply to it): see
  "Shared deps image". The tests fail if the example env file would render
  `:latest` for the three built images, and they pin the `deps` exception.

## Where it runs

**Owner confirmed (2026-12-16, recorded on #408 and #427):** production is
the native-Ubuntu laptop described in `_docs/deploy-host.md`, running the
`ytdigest` release stack managed by `ops/host/deploy.sh`. The owner's WSL
machine is dev and staging only: `ytdigest-dev` and `ytdigest-staging` share
its Docker Desktop daemon, so the shared-daemon precautions below apply between
those two, and with the WSL machine's own `ytdigest` stack if one runs there.

- **Separate daemon from production.** Production runs on a different machine,
  so staging on the WSL machine shares a daemon only with dev (and with a
  `ytdigest` stack on that machine, if any). Never start staging on the prod
  laptop, whose daemon runs the deploy host's production release stack managed
  by `deploy.sh`: the Whisper/LLM exclusion is per database, so two stacks
  there would not exclude each other, and RAM and CPU would run out.
- **Shared daemon (supported).** Staging runs beside `ytdigest-dev` (and any
  `ytdigest` stack on the WSL machine), with these precautions:
  - Own volumes (`ytdigest-staging_*`), own network names, own containers; only
    the image names and `ytdigest-deps:latest` are shared (see above and below).
  - `web` on `127.0.0.1:8081`, not 8080 (prod) or 5173 (dev).
  - Summarizer: `SUMMARIZER=free` by default. With `ollama`, staging shares the
    host's one Ollama with the running stack, and the Whisper/LLM exclusion does
    not span two databases: do not run both analyzers or transcribers at once.
  - RAM and CPU compete with the running stack: `WHISPER_MODEL=tiny` (or
    `base`), a low `TRANSCRIBER_CPUS`, start only on demand and stop when done.

### Shared deps image

`up --build` rebuilds `ytdigest-deps:latest`, the base of the Whisper image.
On a shared daemon that retags the name the running stack's next Whisper build
would use. No running container is replaced (containers keep the image they were
created from); the risk is a changed base for the next `--build` elsewhere.
Simplest mitigation, no compose change: build staging from a commit whose
backend dependencies match the running stack's (same `requirements.*.lock` and
`ops/Dockerfile.backend`; then the rebuild reuses the cache and the image ID does
not change). Check with
`docker image inspect ytdigest-deps:latest --format '{{.Id}}'` before and after
the first `up --build`. If it changed and the other stack must keep its old
base, rebuild that stack's images from its own checkout the next time it is
built, which restores the name.

- **Tunnel.** One tunnel per environment, one connector per tunnel. Staging's
  credentials JSON lives only on the staging machine. Never copy prod's or
  dev's JSON there, or staging's to another machine: a second connector on one
  tunnel load-balances real users onto the wrong stack.

## Owner actions (agents never run these)

On your own machine, for the staging tunnel only. Do the Access app **before**
the DNS route is used: until it exists the hostname is open to anyone, and
`POST /api/videos` spends compute.

```bash
cloudflared tunnel login
cloudflared tunnel create <staging-tunnel-name>   # prints the tunnel ID; writes ~/.cloudflared/<tunnel-id>.json
```

1. Zero Trust dashboard: Access -> Applications -> Add -> Self-hosted, hostname
   `staging-ytdigest.devopsdojo.click`, one Allow policy listing exact emails
   (no Everyone, no email domain, no Bypass), hostname-scoped HSTS.
2. Then the DNS route, by ID (right after `create` the name can briefly be
   "not found"):

```bash
cloudflared tunnel route dns <tunnel-id> staging-ytdigest.devopsdojo.click
```

3. Keep the credentials JSON outside the checkout on the staging machine, owned
   by uid 65532 with mode 400 (see "Public access" in `deploy-host.md`), and set
   `PUBLIC_HOSTNAME`, `CLOUDFLARED_TUNNEL_ID` and `CLOUDFLARED_CREDENTIALS_FILE`
   in `.env.staging`.

Staging does not need a public hostname for a quick check: with the three
tunnel variables empty, `web` is still on `127.0.0.1:8081`.

## Set up (once)

A separate clone, so building a candidate never moves dev's working tree:

```bash
git clone git@github.com:ulyss-1/simple_video_summariser.git ~/ytdigest-staging
cd ~/ytdigest-staging
cp .env.staging.example .env.staging
chmod 600 .env.staging
```

Edit `.env.staging`: `POSTGRES_PASSWORD` (its own), the summarizer keys you
want (no Anthropic key), and `IMAGE_TAG`. The clone has no `compose.override.yml`
selected by any command below, because every command names `-f compose.yml`.

## Start a release candidate

On the WSL machine, with Docker Desktop running. Check out the candidate (the
commit on the `release` branch that will become the next `v*` tag), set a new
`IMAGE_TAG` for it in `.env.staging`, then:

```bash
cd ~/ytdigest-staging
git fetch origin
git checkout --detach <candidate-commit>
docker compose -p ytdigest-staging --env-file .env.staging -f compose.yml config >/dev/null
docker compose -p ytdigest-staging --env-file .env.staging -f compose.yml up -d --build --wait
```

With the tunnel (after the owner actions above):

```bash
docker compose -p ytdigest-staging --env-file .env.staging -f compose.yml -f compose.tunnel.yml config >/dev/null
docker compose -p ytdigest-staging --env-file .env.staging -f compose.yml -f compose.tunnel.yml up -d --wait
```

`up` runs the one-shot `migrate` service first. Migrations never run on startup
of the other services.

## Check

```bash
docker compose -p ytdigest-staging --env-file .env.staging -f compose.yml ps
docker compose -p ytdigest-staging --env-file .env.staging -f compose.yml logs --tail 100 api
curl -fsS http://127.0.0.1:8081/api/healthz
docker compose -p ytdigest-staging --env-file .env.staging -f compose.yml -f compose.tunnel.yml ps cloudflared
```

Submit a video or two and one tiny channel by hand, and run the checks the
release needs. Verify the separation on the machine:

```bash
docker volume ls --filter name=ytdigest-staging_
docker compose -p ytdigest-staging --env-file .env.staging -f compose.yml images
ss -ltn | grep -E ':(8080|8081)\b'
```

Expect `ytdigest-staging_` volumes of their own, images named
`ytdigest-*:staging-<candidate>` and not `:latest`, and `web` of each stack on
a different loopback port.

## Stop

Stopping keeps the data for the next check:

```bash
docker compose -p ytdigest-staging --env-file .env.staging -f compose.yml -f compose.tunnel.yml stop
```

(Leave `-f compose.tunnel.yml` out if the tunnel was never used.)

## Tear down and roll back

To retire staging entirely, in this order:

1. Stop `cloudflared`:
   `docker compose -p ytdigest-staging --env-file .env.staging -f compose.yml -f compose.tunnel.yml stop cloudflared`.
2. Owner: remove the DNS route in the Cloudflare dashboard.
3. Owner: remove the Access application.
4. Owner: `cloudflared tunnel delete <tunnel-id>` and delete the credentials
   file on the staging machine.
5. Remove the containers and networks, keeping the data:
   `docker compose -p ytdigest-staging --env-file .env.staging -f compose.yml -f compose.tunnel.yml down`.

Deleting the data is a separate, deliberate choice. The command below deletes
exactly the three volumes `ytdigest-staging_pgdata` (the staging database),
`ytdigest-staging_audio` and `ytdigest-staging_whisper-models` (re-downloaded on
the next run). It is the only place this runbook uses `-v`, and it must name
`-p ytdigest-staging`; run `docker volume ls --filter name=ytdigest-staging_`
first and check the project on the command line twice:

```bash
docker compose -p ytdigest-staging --env-file .env.staging -f compose.yml down -v
```

Never run it with any other project name and never without `-p`: on a shared
daemon a wrong project name would delete another stack's database.

## Checked by tests

`tests/ops/test_staging_doc.py` reads this file and `.env.staging.example`
(no Docker): every `docker compose` command here names `-p ytdigest-staging`
and `-f compose.yml`, never the dev overlay, uses `-v` only in the teardown
section, and the env file holds no real value. `tests/test_staging_docker.py`
renders `docker compose ... config` (read-only, no stack started) and checks
the project name, the image tags, the port, and the tunnel hostname and secret
path.
