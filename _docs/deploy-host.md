# Deploy-host runbook

How to prepare the Ubuntu server that runs the ytdigest stack
(`compose.yml`, architecture §11) and the #3 transcription bake-off. Follow the
sections in order, then run `ops/host/preflight.sh` to confirm the host is
ready, then do the first deploy, then run the smoke check (§12).

> **This host, specifically.** The target is a Linux laptop running native
> Ubuntu 26.04 LTS (Intel Core i7-4712MQ, 4C/8T; 16 GB RAM), the accepted
> interim production host ("Production releases", #380). Ubuntu 26.10 would
> also do for the Docker path, because the services run in
> `python:3.14-slim` containers, so host parity holds at the container, not
> the interpreter build. This same box is also slated to run a
> k3s cluster (issue #210, "Platform rollout"). Nothing here conflicts with
> that — Docker Engine and k3s coexist — but if k3s is installed first, re-run
> `ops/host/preflight.sh` to confirm Docker's `disk`, `cpu` and `memory`
> headroom still clears the floors with k3s also resident.

Commands that change the system are marked **(sudo)**. The rest are read-only
or run as the deploy account.

---

## 1. Prerequisites and version floors

- **OS:** Ubuntu 26.10 (or 26.04 LTS), 64-bit.
- **Docker Engine ≥ 25.0** — the worker healthcheck's `start_interval` in
  `compose.yml` (#58) needs Engine 25.0+.
- **Docker Compose plugin (v2) ≥ 2.24.0** — `deploy.resources.limits` honoured
  outside Swarm (§11.5), `build.additional_contexts` with `service:`,
  `start_interval`, and `up --wait --wait-timeout` all require 2.24.0+. If a
  later Compose feature used by `compose.yml` turns out to need a higher
  version, raise this floor and cite the Compose release note.
- **Hardware floors** (checked by the preflight): ≥ 4 CPUs (so
  `TRANSCRIBER_CPUS=3.0` is accepted — Docker rejects a CPU quota above the
  host count), ≥ 12 GB RAM, ≥ 40 GB free on Docker's data root.

Legacy `docker-compose` v1 (the Python script, `docker-compose` with a hyphen)
is **not** used anywhere; install only the v2 plugin (`docker compose`, a
space).

---

## 2. Install Docker Engine and the Compose v2 plugin

From Docker's official apt repository for Ubuntu. **(sudo)** throughout.

```bash
# 2.1 base tools and keyring
sudo apt-get update
sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
  -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc

# 2.2 apt source. VERSION_CODENAME comes from /etc/os-release.
. /etc/os-release
echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

# 2.3 install engine, CLI, containerd, buildx and the compose v2 plugin
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io \
  docker-buildx-plugin docker-compose-plugin
```

> **New Ubuntu release gotcha.** If `sudo apt-get update` reports no Release
> file for `${VERSION_CODENAME}` (Docker's repo lags a brand-new Ubuntu like
> 26.10), pin the previous LTS codename Docker does publish — set
> `VERSION_CODENAME` by hand in step 2.2 to that codename — and note it here.
> Do not build Docker from source.

Enable the daemon at boot, so `restart: unless-stopped` services return after a
reboot. **(sudo)**

```bash
sudo systemctl enable --now docker.service containerd.service
systemctl is-enabled docker        # must print: enabled
docker version --format '{{.Server.Version}}'   # must be >= 25.0
docker compose version --short                   # must be >= 2.24.0
```

**Rootless Docker is not used.** `host-gateway` (how the analyzer reaches the
host's Ollama) and the fixed loopback publish for `web` behave differently under
rootless, and the stack is written for rootful Engine. Do not install rootless
Docker here.

---

## 3. Storage

Docker's images, volumes and build cache must have room. The preflight's `disk`
check wants ≥ 40 GB free on the filesystem holding Docker's data root.

```bash
docker info --format '{{.DockerRootDir}}'    # usually /var/lib/docker
df -h "$(docker info --format '{{.DockerRootDir}}')"
```

If the root filesystem is too small, move the data root **before pulling any
image**. **(sudo)**

```bash
sudo systemctl stop docker
sudo mkdir -p /etc/docker
# edit /etc/docker/daemon.json to add: { "data-root": "/srv/docker" }
sudo rsync -aP /var/lib/docker/ /srv/docker/    # only if moving an existing root
sudo systemctl start docker
docker info --format '{{.DockerRootDir}}'       # confirm the new path
```

**Sizing** (adds up to the preflight's 40 GB default):

| Item                                                                           | Reserved size |
| ------------------------------------------------------------------------------ | ------------: |
| Images: backend, whisper (+~2 GB over backend), web, bake-off (#76)            |          8 GB |
| `whisper-models` volume (~3 GB per large model; ~3 GB for the #3 bake-off set) |          3 GB |
| `audio` volume (`AUDIO_MAX_GB`, default 20)                                    |         20 GB |
| `pgdata` volume                                                                |          4 GB |
| build cache                                                                    |          5 GB |
| **Total**                                                                      |     **40 GB** |

Reclaim space with `docker builder prune` and `docker image prune`.
**`docker compose down -v` deletes `pgdata`** — never run it on the server.

**Back up `pgdata` before relying on this host (#150).** The named volume is
the only copy of every transcript and analysis. `_docs/backup-restore.md` sets
up a nightly encrypted `pg_dump` pushed off-host to Cloudflare R2, a restore
drill, and the disaster-recovery steps; do its "Steps you must do" after the
first deploy (section 11) and before treating the host as production.

---

## 4. Access

- The **`docker` group is root-equivalent** (a member can start a container
  that mounts `/`). Add only named deploy accounts.

  ```bash
  sudo usermod -aG docker <deploy-user>     # (sudo)
  getent group docker                       # list members; audit this
  ```

- Clone the repo over a **read-only deploy key** (or HTTPS with a read-only
  token) into one fixed directory owned by the deploy account. Nobody edits the
  server checkout by hand; updates are release tags deployed with
  `ops/host/deploy.sh` ("Production releases", #380).

---

## 5. Get the repo onto the host

```bash
sudo install -d -o <deploy-user> -g <deploy-user> /opt/ytdigest     # (sudo)
sudo -u <deploy-user> git clone git@github.com:ulyss-1/simple_video_summariser.git /opt/ytdigest
cd /opt/ytdigest
```

All later commands run from `/opt/ytdigest` as the deploy account.

---

## 6. `.env` and secrets

The server's `.env` lives in the checkout root, owned by the deploy account,
mode `600`.

```bash
cp .env.example .env
chmod 600 .env
```

Then edit `.env`:

- **Free providers with the local fallback (#392, after #393 is deployed)** — set
  `SUMMARIZER=free`, `FREE_LLM_LOCAL_FALLBACK=1` and `OLLAMA_NUM_CTX=16384`, and
  raise `ANALYZE_MAX_RUNTIME_SEC`: `gemma4:e4b` needs 62 to 75 s of model time per
  minute of video, so a video of about 95 minutes or more that runs mostly on the
  local model exceeds the default 7200. Section 8 covers `ollama pull`.

- **`COMPOSE_FILE=compose.yml`** — add this line. It stops a bare
  `docker compose` on the host from merging the dev overlay
  `compose.override.yml` (which carries source bind mounts and
  `WHISPER_MODEL=tiny`; #59). `.env.example` must **not** set `COMPOSE_FILE`,
  or it would break the dev overlay on developer machines.
- **`POSTGRES_PASSWORD`** — a strong value using only `[A-Za-z0-9_-]` (it is
  inserted unencoded into `DATABASE_URL`; #58). Generate one with:

  ```bash
  tr -dc 'A-Za-z0-9_-' < /dev/urandom | head -c 40; echo
  ```

- **Anthropic, legacy environment mode** — only if running
  `SUMMARIZER=anthropic`: put `ANTHROPIC_API_KEY` in `.env` (mode 600), never in
  a shell profile, shell history, or on a command line. Leave
  `ANTHROPIC_API_KEY_FILE` empty and deploy with the base command below.
- **Ollama mode** — leave both Anthropic variables empty and use the base
  command. No secret file is required. The deploy host sets
  `OLLAMA_NUM_CTX=16384` in `.env` (owner decision after #382; the default
  8192 ran out of context on some videos). The cost is the KV cache of the
  model the host's Ollama keeps loaded, up to about 1 GB more with the
  transcriber stopped; running beside the Whisper transcriber was not
  measured.
- **Anthropic, recommended file mode** — create the file outside the checkout
  as the deploy account, without putting the key in a command argument or shell
  history:

  ```bash
  install -d -m 700 "$HOME/.config/ytdigest"
  umask 077
  read -rsp 'Anthropic API key: ' ANTHROPIC_KEY; printf '\n'
  printf '%s' "$ANTHROPIC_KEY" > "$HOME/.config/ytdigest/anthropic_api_key"
  unset ANTHROPIC_KEY
  chmod 600 "$HOME/.config/ytdigest/anthropic_api_key"
  ```

  The deploy account must own the file. Remove the legacy
  `ANTHROPIC_API_KEY` line from `.env`, then set only the non-secret path:

  ```dotenv
  ANTHROPIC_API_KEY_FILE=/home/<deploy-user>/.config/ytdigest/anthropic_api_key
  ```

  A missing variable makes Compose configuration fail; a missing file makes
  deployment fail. Do not create a dummy or empty fallback.

`.env` is gitignored; never commit it.

---

## 7. Networking and egress

No inbound port is open; `web` stays on `127.0.0.1:8080` (§11.4, D13), and the
optional tunnel connector (#426, "Public access") dials out. Outbound the host
and containers need:

| Destination                                                     | For                                                                    |
| --------------------------------------------------------------- | ---------------------------------------------------------------------- |
| `www.youtube.com`, `*.googlevideo.com`                          | video metadata and audio (yt-dlp)                                      |
| `huggingface.co`, `cas-bridge.xethub.hf.co`, `us.aws.cdn.hf.co` | Whisper models (the Xet CDN; the old `cdn-lfs.huggingface.co` is gone) |
| `pypi.org`, `files.pythonhosted.org`                            | image builds                                                           |
| `deb.debian.org`                                                | image builds (Debian base)                                             |
| `registry.npmjs.org`                                            | web image build                                                        |
| `registry-1.docker.io`                                          | base images                                                            |
| `api.anthropic.com`                                             | only when `SUMMARIZER=anthropic`                                       |
| Cloudflare edge: TCP and UDP 7844, TCP 443                      | only with `compose.tunnel.yml` (cloudflared); allow outbound in the host firewall |

---

## 8. Ollama

The analyzer reaches the host's Ollama at `http://host.docker.internal:11434`
(`extra_hosts: host.docker.internal:host-gateway`). On Linux, Ollama defaults
to `127.0.0.1:11434`, which containers **cannot** reach through host-gateway.
Bind it to an address containers can reach.

**Default choice (used here): bind to the Docker bridge gateway**
(`docker0`, `172.17.0.1`). It is not exposed on any external interface, and
needs no firewall rule unless the host firewall is active with default-deny
incoming (see "Host firewall" below). Install the committed drop-in. **(sudo)**

```bash
sudo install -D -m 644 ops/host/ollama.override.conf \
  /etc/systemd/system/ollama.service.d/override.conf
sudo systemctl daemon-reload
sudo systemctl restart ollama
```

Model choice and measured speed on this host: `_docs/ollama-model-benchmark.md`.
The analyzer context (`OLLAMA_NUM_CTX`, 16384 on this host) is set in `.env` (§6).

Trade-off: Ollama is no longer on `127.0.0.1`, so host-local clients must point
at the bridge address, and Ollama must start after `docker.service` (the
drop-in sets `After=docker.service`). Pull the model:

```bash
OLLAMA_HOST=172.17.0.1:11434 ollama pull "${OLLAMA_MODEL:-qwen3.5:4b}"
```

**Host firewall (ufw active, default deny incoming).** A container reaches the
bridge address as a connection _into the host_, so `ufw` drops it. Symptom:
host `curl http://172.17.0.1:11434/api/tags` works, the container times out
(a DROP, not a refusal), and `ops/host/preflight.sh` FAILs
`ollama-from-container`. Found on the ProBook (2026-11-02). Allow Docker's
private ranges to reach only the bridge address and port. **(sudo)**

```bash
sudo ufw allow from 172.16.0.0/12 to 172.17.0.1 port 11434 proto tcp \
  comment 'Ollama from Docker bridges'
sudo ufw status numbered
```

The rule opens nothing to the LAN or internet: Ollama listens only on
`172.17.0.1`. If a Compose network uses a subnet outside `172.16.0.0/12`
(Docker falls back to `192.168.x.x` when the pools run out), add one equally
scoped rule for it. List subnets with
`docker network inspect $(docker network ls -q) --format '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}'`.

**Alternative: bind to `0.0.0.0` with firewall rules** that allow 11434 only
from Docker's default bridge address pool and deny it everywhere else. This
also keeps Ollama available to host-local clients but requires maintained
firewall policy. Set `OLLAMA_HOST=0.0.0.0:11434`, then apply these rules.
**(sudo)**

```bash
sudo ufw allow in on docker0 from 172.17.0.0/16 to any port 11434 proto tcp
sudo ufw deny in to any port 11434 proto tcp
sudo ufw status numbered
```

If Docker uses additional bridge pools, add one equally scoped allow rule per
pool before the deny rule. An active `ufw` default-deny also blocks
container-to-host traffic unless those Docker bridge ranges are allowed. Never
use a broad `ufw allow 11434/tcp`; the bridge-gateway default above avoids this
firewall maintenance.

**Analysis with a local model pauses transcription (#393).** On this host a local
model cannot run beside a Whisper `large-v3` transcription (both thrash: see
`_docs/ollama-model-benchmark.md`), so the analyzer and the transcriber never
overlap while the model is local. A database advisory lock decides it: an analysis
takes it before its first request to Ollama, a transcription holds it while it
runs. A running transcription is never killed and a running analysis is never
interrupted; the side that arrives second waits.

What you see: the waiting job is `pending` with a future `run_after` and its
`last_error` reads `deferred: local_llm_busy` (a transcribe job waiting for an
analysis), `deferred: whisper_busy` (an analysis waiting for a transcription) or
`deferred: analysis_waiting` (a transcription stepping aside for a waiting
analysis). It retries about every 30 s and spends no attempt, so nothing dead-letters.
A transcription steps aside only for an analysis that is due or at most 2 min past
due; if the analyzer is down or stuck longer than that, transcription goes on.
The Ops page shows the text in the error column, and `/metrics` has
`jobs_deferred{reason}`, the number of jobs deferred right now. With a long
transcription backlog the analyses start between transcriptions; with a long
analysis backlog the transcriptions start when it drains. A remote provider
(`SUMMARIZER=anthropic`, or a free-tier answer) takes no part. The lock is per
database, so it covers one deployment, not an Ollama shared with another host.

**This host runs production only (#410).** Dev runs on the owner's WSL machine,
never on this host, so no second compose stack shares this Ollama, these 8 CPUs
or this 14 GB of RAM, and the per-database lock above covers everything that
runs here. Do not start a `ytdigest-staging` stack (`_docs/staging.md`; its
"Where it runs" section covers a shared daemon), a `ytdigest-dev` stack, a Whisper transcription or a
local-model analysis from a dev checkout on this host. Two stacks here would
not exclude each other (each has its own Postgres), and two transcribers plus
the model exceed RAM.

**Free-tier local fallback (#392).** With `FREE_LLM_LOCAL_FALLBACK=1` run
`ollama pull gemma4:e4b`. The analyzer reaches the same `OLLAMA_HOST` through the
same ufw rule as `SUMMARIZER=ollama`; `ops/host/preflight.sh`'s
`ollama-from-container` check verifies it. Memory: the gemma runner takes 7.6 to
8.2 GB, so the transcriber is paused (#393 lock) while an analyze job uses it,
and the model is unloaded before the lock is released.

---

## 9. UID/GID for host-mounted output

All project images run as `app`, UID/GID `10001` (`ops/Dockerfile.backend`,
#55). Named volumes need no host action — Docker sets their ownership. Only a
**host directory bind-mounted for output** (e.g. #76's bake-off report dir)
needs creating with that owner. **(sudo)**

```bash
sudo install -d -o 10001 -g 10001 /srv/ytdigest-bakeoff
```

To read that output as the deploy account without running containers as root,
add the deploy account to group `10001`, or `chmod g+r` the files.

---

## 10. Run the preflight

From the checkout root, as the deploy account:

```bash
ops/host/preflight.sh
```

It prints one `PASS | WARN | FAIL <check>: <detail>` line per requirement and
exits 0 when nothing FAILs (WARNs allowed), 1 when any check FAILs, 2 on a
usage error. It is read-only: it installs nothing, edits no config, never runs
`sudo`, and never prints a secret. Fix every FAIL before deploying; review each
WARN. `ops/host/preflight.sh --help` lists all checks and their threshold
variables.

The container checks run in the backend's pinned Python base image, with
`--pull=never`. On a fresh host that image is absent: the preflight FAILs
`ollama-from-container` and `egress` and prints the exact `docker pull`
command. Run it, then run the preflight again.

---

## 11. First deploy

Migrations run as a standalone one-shot, never automatically on startup
(AGENTS.md; concurrent replicas racing a migration can corrupt the schema).

Ollama or legacy Anthropic environment mode:

```bash
docker compose -f compose.yml run --rm migrate
# The production path never merges the dev overlay.
docker compose -f compose.yml up -d --build
```

Anthropic file mode instead uses both files for migration and startup:

```bash
docker compose -f compose.yml -f compose.anthropic.yml run --rm migrate
docker compose -f compose.yml -f compose.anthropic.yml up -d --build
```

Before and after an Anthropic file-mode deployment, verify that neither the
resolved model nor the analyzer container environment carries the key. These
commands print names and paths only; inspect the output and do not paste the
key into either command:

```bash
docker compose -f compose.yml -f compose.anthropic.yml config --format json \
  | grep -E 'ANTHROPIC_API_KEY|anthropic_api_key'
docker inspect ytdigest-analyzer-1 --format '{{range .Config.Env}}{{println .}}{{end}}' \
  | grep ANTHROPIC
```

The resolved config must contain only `ANTHROPIC_API_KEY_FILE` and the secret
path/source, never `ANTHROPIC_API_KEY`. The inspect output must contain only
`ANTHROPIC_API_KEY_FILE=/run/secrets/anthropic_api_key`. Container names can
differ; obtain the analyzer name with `docker compose ps analyzer`.

Sanity checks:

```bash
# no dev overlay leaked in: no bind mounts, no tiny model
docker compose config | grep -E 'type: bind|WHISPER_MODEL:\s*"?tiny"?' || echo "clean"

docker compose ps          # services healthy
```

`web` runs nginx as a non-root user (`nginx/nginx-unprivileged:1.30-alpine`)
on container port 8080 and is published on `127.0.0.1:8080` only
(`127.0.0.1:8080:8080`); put it behind the host reverse
proxy or the opt-in tunnel overlay ("Public access", #426) for TLS. Production
updates are release tags deployed with `ops/host/deploy.sh <tag>` ("Production
releases", #380), which builds, backs up, migrates and starts in a fixed
order; the commands above are what it runs, with `IMAGE_TAG` set to the tag. A red "base image digest check"
run means bump the stale base-image digest (nginx, node, python or postgres)
per architecture.md §11.3; a red "stable line superseded" or "line withdrawn
upstream" annotation means move the nginx line as described in the same
paragraph, and a red "line nears end of life" or "line is past end of life"
annotation means move the node, python or postgres line as described there too. Then follow the usual update steps. A `postgres`
digest bump recreates `db` on the next `docker compose -f compose.yml up -d
--build`: a short database restart on the same major version, with the data
staying in the `pgdata` volume. After an update, re-run §12.

---

## 12. Smoke check

A manual operator step. It sends one real video through the freshly deployed
stack over the public network (real YouTube through yt-dlp) and the host
Ollama (§8). With the default `SUMMARIZER=ollama` it costs no API money. Pytest
and CI never run it: `tests/test_pipeline_smoke_docker.py` (#137) is the
automated, hermetic counterpart, with a fake `yt_dlp`, a stub Ollama and no
egress. This step proves what #137 cannot: the real extractor, the analyzer
reaching the host Ollama through `host-gateway`, and a real model producing a
valid analysis.

The video is `iG9CE55wbtY` (TED, "Do schools kill creativity?", 1203 s), the
same one #137 replays. It has manual English captions, so the path is
`ingest` then `analyze` with no `transcribe` job. Ingest is captions-first (#416), so
the Whisper override flag must be unset or `0` in the host `.env` (see `.env.example`): with `1` the captions are
ignored and the smoke video goes to Whisper.

**Preconditions**

- §11 is done and `docker compose ps` shows the services healthy.
- The Ollama model was pulled (§8).
- Commands run on the deploy host against `127.0.0.1:8080` (the `web` port), never
  through the public tunnel hostname, which Cloudflare Access fronts.

API calls used below (nginx strips `/api`): `POST /api/videos`,
`GET /api/videos/{video_id}`, `DELETE /api/videos/{video_id}` and
`GET /api/ops/jobs`.

### Guard: no spend

Show the analyzer's summarizer and model before submitting anything:

```bash
docker compose exec analyzer printenv SUMMARIZER OLLAMA_MODEL
```

**Stop** unless the first line is `ollama` or `free`. `anthropic` spends money
on a real key. With `ollama`, note the second line: the pass check compares it
with `analysis.model`. With `free` (§6), the transcript goes to the
third-party free-tier providers whose keys are set, and the pass check expects
the label `free-tier` instead. Also run
`docker compose exec analyzer printenv FREE_LLM_LOCAL_FALLBACK`: with `1` the
host Ollama is the last resort.

### Clean start

Delete any earlier copy. It prints only the HTTP status code:

```bash
curl -s -o /dev/null -w '%{http_code}\n' -X DELETE \
  http://127.0.0.1:8080/api/videos/iG9CE55wbtY
```

- `204` or `404`: continue.
- `409`: a job is still running. Wait for it, or check `GET /api/ops/jobs`
  (see "When it fails"), then repeat the delete.

Why: a re-submit of an existing video answers `200` with `"created": false`
and nothing new runs, so it proves nothing. Delete removes the video's jobs;
the submit below clears the deletion tombstone and starts one new `ingest`.

### Submit

```bash
curl -s -w '\n%{http_code}\n' -X POST http://127.0.0.1:8080/api/videos \
  -H 'Content-Type: application/json' \
  -d '{"url": "https://www.youtube.com/watch?v=iG9CE55wbtY"}'
```

Expected: `202` with `"created": true` and a `job_id`. A `200` with
`"created": false` means the clean start was skipped: go back to it. A `422`
means the URL was mistyped. Always send the full watch URL, never a bare ID (an
ID can start with `-`).

### Wait

One loop, polling every 30 s with a deadline of 130 minutes. The deadline is
`INGEST_MAX_RUNTIME_SEC` + `ANALYZE_MAX_RUNTIME_SEC`, 600 + 7200 s by default.
It stops early on `done`, `failed` or `unavailable`, and at the deadline it
prints the last status it saw instead of waiting forever:

```bash
deadline=$((SECONDS + 7800))
while :; do
  status=$(curl -s http://127.0.0.1:8080/api/videos/iG9CE55wbtY |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])') || status=unknown
  status=${status:-unknown}
  echo "$(date +%T) status=$status"
  case "$status" in done|failed|unavailable) break ;; esac
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "deadline reached, last status: $status"
    break
  fi
  sleep 30
done
```

A 4B model on this CPU is slow (architecture.md §16.7), so most of the wait is
the `analyze` job.

### Pass criteria

Read them from `GET /api/videos/iG9CE55wbtY` and `GET /api/ops/jobs`:

- `status` is `done`
- `transcript.source` is `youtube_manual` and `transcript.language` is `en`
- `analysis.model` equals the `OLLAMA_MODEL` printed by the guard (with
  `SUMMARIZER=free`, the label `free-tier` instead)
- `analysis.tldr` is non-empty
- the video's jobs are exactly one `ingest` and one `analyze`, both
  `state: done`, with **no** `transcribe` job

```bash
curl -s http://127.0.0.1:8080/api/videos/iG9CE55wbtY | python3 -c '
import json, sys
v = json.load(sys.stdin)
t, a = v.get("transcript") or {}, v.get("analysis") or {}
print("status", v["status"])
print("transcript", t.get("source"), t.get("language"))
print("model", a.get("model"), "| tldr non-empty:", bool(a.get("tldr")))'
```

The jobs come from the listing in "When it fails". Take it before the cleanup
below: the delete removes the video's job rows. The analysis text is a real
model's output, so it differs from #137's stub; only the structure above is
compared.

A `done` with the wrong structure is not a pass. If `transcript.source` is not
`youtube_manual`, or a `transcribe` job exists, real caption detection no
longer matches the recorded fixture. Report it as an issue.

### When it fails

List this video's jobs. `GET /api/ops/jobs` has no video filter, newest first,
so the script filters by `video_id` and follows `next_before_id` (at most five
pages of 200, because on a live server planner polls and backfills also
enqueue jobs):

```bash
python3 - <<'PY'
import json, urllib.request
base = "http://127.0.0.1:8080/api/ops/jobs?limit=200"
url = base
for _ in range(5):
    with urllib.request.urlopen(url) as r:
        page = json.load(r)
    for j in page["items"]:
        if j["video_id"] == "iG9CE55wbtY":
            print(j["kind"], j["state"], j["attempts"], j["error_class"], j["last_error"])
    if page["next_before_id"] is None:
        break
    url = base + "&before_id=" + str(page["next_before_id"])
PY
```

Each line is `kind state attempts error_class last_error`. Then read the worker
logs:

```bash
docker compose logs --tail 200 transcriber analyzer
```

| `error_class`        | Meaning and where to look                                                                                                                                                                                        |
| -------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `TRANSIENT_NETWORK`  | Egress is blocked or flaky: §7.                                                                                                                                                                                  |
| `RATE_LIMITED`       | YouTube throttling or its bot check (`HTTP Error 429`, "Sign in to confirm you're not a bot"). The remedy is the optional cookie file (#63); see the comment in `compose.yml`'s `transcriber` service.           |
| `PERMANENT_SOURCE`   | The video itself; `status: unavailable` with `removed`, `private`, `geoblocked` or `agegated`. Replace the ID in this section, in a reviewed change, with another public video that has manual English captions. |
| `LLM_UNAVAILABLE`    | Ollama binding and model: §8.                                                                                                                                                                                    |
| `LLM_INVALID_OUTPUT` | The model's reply failed validation. It is retried; report a `dead` analyze job as an issue.                                                                                                                     |

A log line `No supported JavaScript runtime` is a real fault since #134: the
image ships Deno and `yt-dlp-ejs`, so it means the image is not the expected
one (check `docker compose exec transcriber yt-dlp -v`, which lists
`JS runtimes: deno-...`) and formats may be silently missing.

### Cleanup

```bash
curl -s -o /dev/null -w '%{http_code}\n' -X DELETE \
  http://127.0.0.1:8080/api/videos/iG9CE55wbtY
```

Expect `204`. You may keep the video instead: the next run's clean start
deletes it anyway.

---

## Public access (Cloudflare Tunnel)

Optional (#426). `cloudflared` is a service of the compose stack, defined in
the opt-in overlay `compose.tunnel.yml`; it is not a host systemd unit. It
dials out to Cloudflare and forwards to `http://web:8080` over a private
`tunnel` network that only `web` and `cloudflared` join (it cannot reach `api`
or `db`). `web` still publishes only `127.0.0.1:${WEB_HOST_PORT-8080}`.
Nothing listens inbound.

**One tunnel per environment, one connector per tunnel.** Prod, dev and
staging each have their own tunnel, hostname and credentials file. Two
connectors on one tunnel load-balance traffic between machines, so **never
copy a credentials JSON to a second machine**. Do not run a host
`cloudflared.service` next to the container: remove the old host-side service
and its `/etc/cloudflared` config (owner action on the host).

Variables (`.env`, all empty by default, which means the tunnel is off):

| Variable                       | Value                                                   |
| ------------------------------ | ------------------------------------------------------- |
| `PUBLIC_HOSTNAME`              | this environment's public hostname                      |
| `CLOUDFLARED_TUNNEL_ID`        | ID printed by `cloudflared tunnel create`               |
| `CLOUDFLARED_CREDENTIALS_FILE` | host path of the credentials JSON, outside the checkout |

The credentials JSON is mounted as a compose secret on `cloudflared` only.
Compose keeps the host file's owner and mode and ignores `uid/gid/mode`, and
the image runs as a non-root user (uid 65532), so the file must be readable by
that user: `sudo chown 65532:65532 <file>` and `sudo chmod 400 <file>`.
Tokens (`TUNNEL_TOKEN`) are not used: the routes live in the rendered config,
not in the dashboard.

Enable by listing the overlay explicitly, or once in `.env`
(`COMPOSE_FILE=compose.yml:compose.tunnel.yml`):

```bash
docker compose -f compose.yml -f compose.tunnel.yml config >/dev/null  # names a missing variable
docker compose -f compose.yml -f compose.tunnel.yml up -d
docker compose -f compose.yml -f compose.tunnel.yml ps cloudflared     # healthy
docker compose -f compose.yml -f compose.tunnel.yml logs cloudflared
```

Never use `down -v`. Without the overlay every compose command behaves as
before.

### Owner actions (on your own machine; agents never run these)

```bash
cloudflared tunnel login
cloudflared tunnel create <tunnel-name>   # prints the tunnel ID; writes ~/.cloudflared/<tunnel-id>.json
cloudflared tunnel route dns <tunnel-id> <hostname>
# route by ID: right after `create`, the name can briefly be "not found"
```

Copy the JSON to the one host that runs this environment's stack, set the
three variables, and enable the overlay. Then in the Zero Trust dashboard (not
in this repo): Access -> Applications -> Add -> Self-hosted, the hostname,
**one Allow policy listing exact emails** (no Everyone, no email domain, no
Bypass), and hostname-scoped HSTS. The app has no login of its own, so do this
before sharing the hostname: until then the URL is open to anyone, and
`POST /api/videos` spends transcription and LLM time.

### Rollback

1. `docker compose -f compose.yml -f compose.tunnel.yml stop cloudflared`
   (or `up -d` without the overlay). The stack keeps running on loopback.
2. Remove the DNS route in the Cloudflare dashboard.
3. Remove the Access application.
4. `cloudflared tunnel delete <tunnel-id>` and delete the credentials file.

Dev on WSL (`dev-ytdigest...`) uses its own tunnel the same way, or no tunnel.
Staging (#427) is another project with its own tunnel on the owner's WSL
machine, not on this host: `_docs/staging.md`.
The k3s plan is `_docs/k3s-rollout.md` (#210).
---

## Production releases (#380)

Production is Compose project `ytdigest`, run from its own clone
`/opt/ytdigest`, detached at a release tag, with its own `.env` and
per-release image tags. Releases are promoted from the `release` branch by a
`v*` tag and deployed by one script, `ops/host/deploy.sh`. Dev is project
`ytdigest-dev` on the owner's own machine (#410); this host runs prod only.
Nothing in this section exposes anything to the internet (that is #408).

**Never run `docker compose down -v`** on this host. It deletes
`ytdigest_pgdata`, the production database. The script never calls `down`.

### Interim production host (owner decision 0)

This host is a Linux laptop (Intel Core i7-4712MQ, 16 GB RAM) running native
Ubuntu 26.04 LTS with Docker Engine; it is not WSL and not Docker Desktop. It
is the accepted interim production host; #149 stays open for a real server and
#210 is the long-term platform. Named risks:

- **Suspend and lid-close stop everything**, including the backup timers
  (#150; `Persistent=true` catches a missed run up after wake). Keep the lid
  open or set `HandleLidSwitch=ignore` in `/etc/systemd/logind.conf` **(sudo)**,
  and turn automatic suspend off.
- **Docker starts at boot** (`systemctl is-enabled docker` printed `enabled`
  on 2026-11-28), and every service has `restart: unless-stopped`, so a reboot
  brings the stack back without a login.
- **One disk, no UPS.** A power cut can take the host down mid-write; the only
  copy that survives a dead disk is the off-host restic backup (#150).
- **Shared with a desktop session.** Whatever else runs on the laptop competes
  for the 16 GB with Whisper and the local LLM.

### Layout

| What            | Production                                                                            | Dev (owner's machine)                                  |
| --------------- | ------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| Checkout        | `/opt/ytdigest`, detached at a `v*` tag                                               | any clone, any branch                                  |
| Compose project | `ytdigest` (volumes `ytdigest_*`)                                                     | `ytdigest-dev`                                         |
| `.env`          | `COMPOSE_FILE=compose.yml` (plus overlays), `COMPOSE_PROJECT_NAME=ytdigest`, mode 600 | `COMPOSE_PROJECT_NAME=ytdigest-dev`, no `COMPOSE_FILE` |
| Images          | `ytdigest-{backend,whisper,web}:vX.Y.Z`                                               | `ytdigest-*:latest` (`IMAGE_TAG` unset or `latest`)    |
| State           | `/var/lib/ytdigest-deploy/` (mode 700)                                                | none                                                   |

`compose.yml` tags the three built images `${IMAGE_TAG:-latest}`. The deploy
script sets `IMAGE_TAG` to the release tag on every Compose call, so a dev
build (always `latest`) cannot change what a production recreate uses, and
the previous release's images stay on the host for a rollback.

A manual `docker compose -f compose.yml up -d` in `/opt/ytdigest` without
`IMAGE_TAG` would recreate production onto `:latest` images. For any manual
command, use the passthrough, which adds the deployed tag and the project and
files:

```bash
ops/host/deploy.sh --compose ps
ops/host/deploy.sh --compose logs --tail 100 analyzer
ops/host/deploy.sh --compose restart transcriber
ops/host/deploy.sh --status      # state.json: last attempt and last good deploy
```

### What `ops/host/deploy.sh <tag>` does

1. **Preflight.** Refuses, with one line and a non-zero exit: a tag that does
   not match `^v[0-9]+\.[0-9]+\.[0-9]+$`; a dirty checkout; a `.env` with no
   `COMPOSE_FILE`, one that names `compose.override.yml` or a file other than
   `compose.yml`, `compose.anthropic.yml`, `compose.tunnel.yml`, or a
   `COMPOSE_PROJECT_NAME` other than `ytdigest`; `CLOUDFLARED_TUNNEL_ID` or
   `ANTHROPIC_API_KEY_FILE` set without its overlay listed; the tunnel overlay
   while a host `cloudflared.service` is active; and any existing `ytdigest`
   container made with the dev overlay (its Compose files label names
   `compose.override.yml`, it has a source bind mount under `/app`, or it runs
   `WHISPER_MODEL=tiny`).
2. **Fetch and verify.** Fetches `release` and the tag (a tag that moved on
   GitHub is refused, never forced) and refuses a tag that is not an ancestor
   of `origin/release`. It reads the tag's Alembic head from
   `migrations/versions` and the database's revision from `db`, and refuses a
   tag whose head is behind the database unless `--allow-schema-behind` is
   given.
3. **Build** all images as `:<tag>`.
4. **Backup** with `ops/host/pg-backup.sh` when the tag brings a new Alembic
   revision; it prints the snapshot id.
5. **`run --rm migrate`**, then **the gate**: `up -d --wait` of the core
   services and a **health check** of `http://127.0.0.1:8080/api/healthz`,
   both inside one deadline (see "Health gate and automatic rollback").
6. **`cloudflared`**, when the tunnel overlay is configured, in a step of its
   own after the gate passed (see below).

Compose always gets `-p ytdigest -f compose.yml` plus the overlays `.env`'s
`COMPOSE_FILE` lists. A failure before `migrate` puts the checkout back and
leaves the running containers untouched. A failed `migrate` exits non-zero,
names the stage, and prints the previous tag and the exact rollback command;
it is not rolled back automatically (nothing was recreated, and the failed
migration ran in a transaction). Running the deployed tag again is a no-op that
exits 0 and writes one log line. One deploy runs at a time (`flock` on
`/var/lib/ytdigest-deploy/deploy.lock`); the lock is held for the whole
sequence, including a rollback.

`/var/lib/ytdigest-deploy/state.json` (mode 600, written to a temporary file
and renamed) holds `tag`, `sha`, `deployed_at`, `alembic_head` (the tag's
Alembic head), `db_before` (the database revision read before the deploy),
`result` and `stage` for the last attempt and for the last good deploy;
`deploy.log` next to it has one line per event. `result` is one of `started`
(written when the attempt begins), `ok`, `failed_before_up`,
`failed_rolled_back`, `failed_no_rollback` (no rollback was safe or possible,
or `cloudflared` failed) and `failed_rollback_failed`. Only `ok` updates the
last good entry; a rollback leaves it as it was. A `started` that is still
there on the next run means the script was killed (or the laptop slept or
restarted) mid-attempt: the next run logs `previous attempt did not finish`
and never treats that tag as last good. Read the state file
(`ops/host/deploy.sh --status`) before doing anything by hand.

### Health gate and automatic rollback (#409)

The gate is `up -d --wait --wait-timeout <N>` of the core services (every
service but `migrate`, `deps` and `cloudflared`), followed by the loopback
`/api/healthz` check, both inside one deadline of `N` seconds:
`DEPLOY_HEALTH_TIMEOUT_SEC`, default **300** (the workers have a 60 s start
period and a cold laptop is slow). It must be a positive integer; anything
else is refused before the deploy starts, with one line saying why.

If the gate fails after the containers were recreated, the script tries to
restore the last good tag by itself, once, and exits non-zero either way (the
deploy failed even if the rollback worked). It restores only when all of this
holds, each checked in this order:

1. rollback is not switched off for this run: **`--no-rollback`** turns the
   automatic rollback off for one run (it is on by default);
2. the state file has a last good deploy (tag, sha, Alembic head) that is not
   the failed tag itself;
3. the database revision (`alembic_version`, read from `db` with a 30 s limit)
   **equals** the last good deploy's `alembic_head`, so the failed deploy
   applied no migration;
4. the last good tag's three images (`ytdigest-{backend,whisper,web}:<tag>`)
   are still on the host.

The restore checks out the last good commit, then runs
`IMAGE_TAG=<last good> docker compose -p ytdigest <same -f list> up -d --wait
--no-build --no-deps <core services>` with the same gate and deadline. It
never runs `migrate`, never builds, never calls `down`, and nothing in the
path touches `ytdigest_pgdata`, `ytdigest_audio` or `ytdigest_whisper-models`.
The restore recreates containers, so it **cancels running jobs**: a
`transcribe` starts over from the beginning and an `analyze` job returns to
`pending` with its attempt refunded, the same cost as the failed attempt had.

A successful rollback prints one line with, in this order, the failed tag, the
stage and reason, the restored tag and the seconds it took
(`ROLLED BACK: failed tag=... stage=... reason="..."; restored tag=...;
rollback took Ns`).

**Two cases never roll back, on purpose.**

- **The schema changed, or may have.** Migrations are forward-only, so once
  one was applied the old code may not fit the database. This covers a
  revision that differs from the last good one and a revision that cannot be
  read (`db` down or unhealthy, query failed or timed out): unknown is unsafe.
  Every migration runs in one transaction (a test checks that none opts out),
  so a failed `migrate` leaves the revision where it was.
- **Only `cloudflared` is unhealthy.** The tunnel is started after the core
  gate passed, so a tunnel fault never triggers a code rollback (the old code
  would not fix it). The new tag stays deployed; the output says
  `FAILED stage=cloudflared`, names the service, and the exit code is 5.

No rollback is attempted either when there is no last good record (the first
production deploy, or an unreadable state file) or when a last good image was
pruned (the message names the image and the command to rebuild it,
`ops/host/deploy.sh <last good tag>`).

In every no-rollback case the stack is left as it is and the script prints the
last good tag, the pre-deploy snapshot id, and these manual steps:

1. `ops/host/deploy.sh --status` and `ops/host/deploy.sh --compose ps` to see
   what is running;
2. if the database was migrated, restore the snapshot with the #150 procedure
   (`ops/host/pg-restore-drill.sh --snapshot <id>` checks it first, then
   `_docs/backup-restore.md`, 6b), and then `ops/host/deploy.sh <last good tag>`;
3. or fix forward: merge a fix, tag a new release and deploy that tag.

If the rollback itself fails its gate, it is not retried: both failures (the
original stage and reason, the rollback stage and reason) are printed with the
same hand-off, and the state is `failed_rollback_failed`. A deploy that changed
`.env` keys or Compose environment defaults can fail its own rollback; the
script never edits `.env`.

Exit codes of a deploy: `0` ok; `1` failed, nothing restored; `2` usage; `3`
failed and rolled back to the last good tag; `4` failed and the rollback
failed too; `5` core services healthy but `cloudflared` is not.

**Unattended runs.** `deploy.sh --latest` (the timer) never redeploys a tag
whose recorded result is a failure (`failed_*`): it logs one line
(`reason=last-attempt-failed`) and exits 0, so a bad tag does not deploy, roll
back, deploy again every interval. To retry the newest tag after fixing the
cause, run `deploy.sh --latest --retry-failed`, or deploy the tag by hand with
`deploy.sh vX.Y.Z`. Nobody is notified of an unattended failure; the signals
are `journalctl -u ytdigest-deploy.service`, the state file and the exit code
(a notification is a possible follow-up).

### Owner: GitHub settings (once)

The repository is public. Create the branch from `master` once, from your own
machine:

```bash
git fetch origin
git push origin origin/master:refs/heads/release
```

Then in GitHub, **Settings -> Rules -> Rulesets**:

- **New branch ruleset** `release-branch`: Enforcement status _Active_; Bypass
  list empty; Target branches _Include by pattern_ `release`; rules
  _Restrict deletions_, _Require a pull request before merging_ (required
  approvals 0, since there is one maintainer), _Block force pushes_. A release
  is a pull request with base `release` and head `master`; GitHub cannot
  restrict the head branch, so only ever open it from `master`.
- **New tag ruleset** `release-tags`: Enforcement status _Active_; Bypass list
  _Repository admin_ (you); Target tags _Include by pattern_ `v*`; rules
  _Restrict creations_, _Restrict updates_, _Restrict deletions_, _Block force
  pushes_. Only you can create or move a `v*` tag.

If the rules are ever missing, the script still fails closed: a tag that is
not an ancestor of `origin/release` is refused, and a moved tag is never
fetched over the old one.

### Owner: first setup on this host

1. A read-only deploy key: GitHub **Settings -> Deploy keys -> Add**, without
   write access, from a key generated as the deploy account
   (`ssh-keygen -t ed25519 -f ~/.ssh/ytdigest_deploy -N ''`). That key is the
   only long-lived credential the deploy needs.
2. The clone and the state directory **(sudo)**:

   ```bash
   sudo install -d -o <deploy-user> -g <deploy-user> /opt/ytdigest
   sudo install -d -m 700 -o <deploy-user> -g <deploy-user> /var/lib/ytdigest-deploy
   GIT_SSH_COMMAND='ssh -i ~/.ssh/ytdigest_deploy -o IdentitiesOnly=yes' \
     git clone git@github.com:ulyss-1/simple_video_summariser.git /opt/ytdigest
   git -C /opt/ytdigest config core.sshCommand 'ssh -i ~/.ssh/ytdigest_deploy -o IdentitiesOnly=yes'
   ```

3. `/opt/ytdigest/.env`, mode 600, per section 6, with these two lines set:

   ```dotenv
   COMPOSE_FILE=compose.yml
   COMPOSE_PROJECT_NAME=ytdigest
   ```

   Add `:compose.anthropic.yml` or `:compose.tunnel.yml` to `COMPOSE_FILE`
   only when that mode is configured. Leave `IMAGE_TAG=latest` as copied; the
   script overrides it.

4. The backup (#150) runs from `/opt/ytdigest` as the same account, so
   `/etc/ytdigest-backup` must be owned by it; re-install the units from the
   new checkout so they point at it:
   `sudo /opt/ytdigest/ops/host/install-pg-backup-units.sh --user <deploy-user>`.

### Owner: moving the live stack into `/opt/ytdigest` (once)

Today the live `ytdigest` stack runs from the dev checkout
`/home/hamlet/proj/simple_video_summariser`. The move keeps the project name,
so Compose re-attaches `ytdigest_pgdata`, `ytdigest_audio` and
`ytdigest_whisper-models` as they are: nothing is copied, renamed or deleted.

1. Check that no job is running (`curl -s http://127.0.0.1:8080/api/ops/jobs`)
   and that nobody else is working against the stack.
2. **Fresh backup and a restore-verified snapshot id**, from the current
   checkout:

   ```bash
   ops/host/pg-backup.sh                       # note snapshot=<id>
   ops/host/pg-restore-drill.sh --snapshot <id>
   ```

   Write the id down. Do not continue unless the drill passes.

3. Record the before state: `docker volume ls | grep ytdigest_`,
   `docker compose -p ytdigest -f compose.yml ps`, `ss -ltn`.
4. Keep a way back. Tag the images the running containers use, so a return
   to the old checkout does not depend on what `:latest` is by then:

   ```bash
   for s in api transcriber web; do
     docker inspect --format '{{.Config.Image}} {{.Image}}' "ytdigest-$s-1"
   done
   docker tag <api image id>         ytdigest-backend:pre-380
   docker tag <transcriber image id> ytdigest-whisper:pre-380
   docker tag <web image id>         ytdigest-web:pre-380
   ```

5. Do "first setup" above, with `.env` copied from the old checkout and the
   two lines adjusted, and the release branch and first tag created.
6. Deploy: `/opt/ytdigest/ops/host/deploy.sh vX.Y.Z`. The containers are
   recreated from the new checkout on the same volumes. The backup step runs
   only if the tag brings a new migration.
7. Verify: `ops/host/deploy.sh --compose ps` (all healthy),
   `docker volume ls | grep ytdigest_` (the same three volumes), the video
   list in the UI, `ss -ltn` (no new listener), and the smoke check (§12).
8. Retire the old checkout as a production source: set
   `COMPOSE_PROJECT_NAME=ytdigest-dev` in its `.env` (or delete that `.env`),
   so a bare `docker compose` there can never touch `ytdigest` again.

Way back, if step 6 or 7 fails: from the old checkout (on a `master` that has
`IMAGE_TAG` support),
`IMAGE_TAG=pre-380 docker compose -p ytdigest -f compose.yml up -d --no-build`,
which recreates the old containers on the same volumes. If the database was
migrated meanwhile, restore the snapshot from step 2
(`_docs/backup-restore.md`, 6b).

The tunnel does not move in this step: the host `cloudflared.service` keeps
forwarding to `127.0.0.1:8080`. Moving it into the stack (`compose.tunnel.yml`,
stop and disable the host service first) is #408; the script refuses the
tunnel overlay while the host service is active.

### Releasing

From your own machine:

1. Open a pull request with base `release` and head `master`; merge it.
2. Tag the merged commit and push the tag:

   ```bash
   git fetch origin
   git tag -a v1.4.0 -m "v1.4.0" origin/release
   git push origin v1.4.0
   ```

3. On the host: `/opt/ytdigest/ops/host/deploy.sh v1.4.0`, or let the timer
   pick it up. Record the tag-to-healthy time from `deploy.log`.

### Rolling back

Run the script with the previous tag (`ops/host/deploy.sh --status` shows the
last good one; a failed deploy prints the exact command):

```bash
/opt/ytdigest/ops/host/deploy.sh v1.3.2
```

The previous release's images are still on the host, so the build is a cache
hit. Migrations are forward-only: if the database is already at a revision
newer than the tag's Alembic head, the script refuses unless you pass
`--allow-schema-behind`, which skips `migrate` and starts the old code on the
newer schema. Do that only when the newer migration is additive; otherwise
restore the pre-deploy snapshot the failed deploy printed
(`_docs/backup-restore.md`, 6b) and then deploy the old tag. A deploy that
fails its health gate without having migrated is rolled back automatically
("Health gate and automatic rollback").

### Optional: the deploy timer

`ops/host/deploy-units/` holds `ytdigest-deploy.service` and
`ytdigest-deploy.timer`. They ship disabled; nothing installs or enables
them. The timer runs `deploy.sh --latest` every 15 minutes: it deploys the
newest `v*` tag that is an ancestor of `origin/release`, does nothing while
another deploy holds the lock, and does not retry a tag whose last attempt
failed (deploy that one by hand, or pass `--retry-failed`). Set
`DEPLOY_HEALTH_TIMEOUT_SEC` in the unit with `Environment=` to change the
gate deadline; `TimeoutStartSec=2h` leaves room for a build, a gate and a
rollback. To enable **(sudo)**:

```bash
for u in ytdigest-deploy.service ytdigest-deploy.timer; do
  sed -e 's|@USER@|<deploy-user>|g' -e 's|@REPO@|/opt/ytdigest|g' \
    /opt/ytdigest/ops/host/deploy-units/$u | sudo tee /etc/systemd/system/$u >/dev/null
done
sudo systemctl daemon-reload
sudo systemctl enable --now ytdigest-deploy.timer
journalctl -u ytdigest-deploy.service    # what each run did
```

### Metrics for the first two releases

Record in the release's issue: inbound ports opened (`ss -ltn` before and
after; target 0), tag-to-healthy seconds, rollback seconds to the previous
tag, and the long-lived credentials on the host (target: one read-only deploy
key).
