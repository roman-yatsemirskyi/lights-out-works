# Running Exposure

Build the image and start the service on port 8080 with one command, run from the folder that contains `result/`:

```
docker build -t exposure result/stage-2 && docker run -d --name exposure -e PORT=8080 -p 8080:8080 exposure
```

Then `GET http://localhost:8080/health` answers `200` with `{"status":"ok"}`. The service needs no other setup and no network at run time. Stop it with `docker stop exposure`.

`PORT` is the port the service listens on inside the container (default 8080); map it to any host port with `-p <host>:<container>`.

`DATA_DIR` is the folder where the service keeps its state (`/app/data` in the image; `exposure-data` in the working folder when it is not set and the service is run without Docker). Every change is written to the operating system before its answer is sent, so the state survives `docker stop`, `docker kill` and a crash of the service. The journal is flushed to the disk about every 50 ms and at a clean shutdown, so a power loss or a crash of the host can lose the last 50 ms of answered changes (risk K6, accepted). The data lives in the container's own disk; to keep it when the container is removed, mount a volume: `docker run -d --name exposure -p 8080:8080 -v exposure-data:/app/data exposure`.

Without Docker, from this folder (`result/stage-2`; Python 3.11 or newer, standard library only):

```
PORT=8080 DATA_DIR=exposure-data python -m exposure
```

On Windows PowerShell the same start is `$env:PORT="8080"; $env:DATA_DIR="exposure-data"; python -m exposure`.

The service loads what is saved before it opens the port, so `GET /health` answers only when the state is back. Exit codes: 0 after SIGTERM or SIGINT; 1 when a write or flush of the data directory fails; 2 when `PORT` is not a port number or the port cannot be bound; 3 when the data directory cannot be used, holds damaged data, or holds a snapshot written by the first service (the service then serves nothing and leaves that directory exactly as it was; move that state with an export there and an import here).

## Ecosystems

A package is its ecosystem and its name together. The ecosystems are `plain` (the default when a body leaves `ecosystem` out), `wren`, `heron` and `crane`; each has its own version text and order, and a version text of one ecosystem is refused in another. Every release, advisory, exposure, upgrade and entry of a deployment's `packages` in an answer carries `"ecosystem"` beside `"package"`. `GET /exposures` takes an optional `ecosystem` query parameter.

## Yanks, freezes and plans

The feed yanks a release with `POST /yanks` and a team (for its own deployments) or operations freezes a deployment for a span of days with `POST /freezes`; both take an `Idempotency-Key`. A plan (`POST /plans`, operations) never upgrades to a yanked release and never upgrades a deployment on a day it is frozen. Upgrades of one `wren`, `heron` or `crane` package to the same version share one slot, however many deployments they cover; each upgrade of a `plain` package takes a slot of its own. Yanks and freezes are kept across a restart and are part of an export.

## Dashboard

`GET /dashboard` serves one page for the operations team; it needs no token and loads nothing from another host. Type the ops token and press Open to see the fleet's summary and its first 50 exposures; the ecosystem list narrows the rows, and Refresh reads the fleet again with the token of the last Open. A wrong token shows an error and no part of the fleet. The page is a plain form: it works without its one small script, and the token is never put in an address.

## Moving a state

`GET /_test/export` returns the whole state as one JSON document (`"version": 2`) and `POST /_test/import` replaces the state with such a document, or with a document exported by the first service (version 1; every package in it becomes `plain`) (answer `204`; a document that was changed, or is incomplete, is refused with `422` and nothing changes). Neither needs a token: like `POST /_test/reset`, they are for tests and for moving a state to another service.
