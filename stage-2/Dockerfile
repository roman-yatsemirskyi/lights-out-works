# Exposure service: Python standard library only, nothing is installed at build time.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DATA_DIR=/app/data

RUN useradd --system --no-create-home --uid 10001 exposure

WORKDIR /app
COPY exposure /app/exposure

# The service keeps its state in DATA_DIR; the user it runs as must be able to write there.
# Mount a volume on it (docker run -v exposure-data:/app/data) to keep the state beyond the container.
RUN mkdir -p /app/data && chown exposure /app/data && chmod 700 /app/data
VOLUME /app/data

USER exposure
EXPOSE 8080
CMD ["python", "-m", "exposure"]
