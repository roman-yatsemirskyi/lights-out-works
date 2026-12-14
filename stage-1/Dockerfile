# Exposure service: Python standard library only, nothing is installed at build time.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN useradd --system --no-create-home --uid 10001 exposure

WORKDIR /app
COPY exposure /app/exposure

USER exposure
EXPOSE 8080
CMD ["python", "-m", "exposure"]
