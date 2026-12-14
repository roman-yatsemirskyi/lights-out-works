# Running Exposure

Build the image and start the service on port 8080 with one command, run from the folder that contains `result/`:

```
docker build -t exposure result/stage-1 && docker run -d --name exposure -e PORT=8080 -p 8080:8080 exposure
```

Then `GET http://localhost:8080/health` answers `200` with `{"status":"ok"}`. The service needs no other setup and no network at run time. Stop it with `docker stop exposure`.

`PORT` is the port the service listens on inside the container (default 8080); map it to any host port with `-p <host>:<container>`.

Without Docker, from this folder (Python 3.11 or newer, standard library only):

```
PORT=8080 python -m exposure
```

State is held in memory in this stage: a restart starts empty.
