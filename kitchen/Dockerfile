FROM ghcr.io/home-assistant/base-python:3.14-alpine3.24-2026.12.0

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

COPY app /app
WORKDIR /app

ARG BUILD_VERSION=dev
ENV KITCHEN_VERSION=${BUILD_VERSION} \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

LABEL \
    org.opencontainers.image.title="Kitchen" \
    org.opencontainers.image.description="Recipes, pantry stock and meal planning for Home Assistant"

# Home Assistant's watchdog restarts the app when this fails.
HEALTHCHECK --interval=60s --timeout=5s --start-period=60s --start-interval=2s \
    CMD wget -q -O /dev/null http://127.0.0.1:8099/health

# The base image hides environment variables from the command without with-contenv.
CMD ["/command/with-contenv", "python3", "-m", "kitchen"]
