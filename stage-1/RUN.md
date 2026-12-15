# Running Exposure

Build the image and start the service on port 8080 with one command, run from the folder that contains `result/`:

```
docker build -t exposure result/stage-1 && docker run -d --name exposure -e PORT=8080 -p 8080:8080 exposure
```

Then `GET http://localhost:8080/health` answers `200` with `{"status":"ok"}`. The service needs no other setup and no network at run time. Stop it with `docker stop exposure`.

`PORT` is the port the service listens on inside the container (default 8080); map it to any host port with `-p <host>:<container>`.

`DATA_DIR` is the folder where the service keeps its state (default `/app/data` in the image, `data` when run without Docker). Every change is written to the operating system before its answer is sent, so the state survives `docker stop`, `docker kill` and a crash of the service. The journal is flushed to the disk about every 50 ms and at a clean shutdown, so a power loss or a crash of the host can lose the last 50 ms of answered changes (risk K6, accepted). The data lives in the container's own disk; to keep it when the container is removed, mount a volume: `docker run -d --name exposure -p 8080:8080 -v exposure-data:/app/data exposure`.

Without Docker, from this folder (Python 3.11 or newer, standard library only):

```
PORT=8080 DATA_DIR=./data python -m exposure
```

The service loads what is saved before it opens the port, so `GET /health` answers only when the state is back. Exit codes: 0 after SIGTERM or SIGINT; 1 when a write or flush of the data directory fails; 2 when `PORT` is not a port number or the port cannot be bound; 3 when the data directory cannot be used or holds damaged data.

`GET /_test/export` returns the whole state as one JSON document and `POST /_test/import` replaces the state with such a document (answer `204`; a document that was changed, or is incomplete, is refused with `422` and nothing changes). Neither needs a token: like `POST /_test/reset`, they are for tests and for moving a state to another service.
