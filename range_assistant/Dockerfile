# Pinned base: Supervisor may pass an Alpine BUILD_FROM, so we ignore it on purpose.
FROM python:3.12-slim-bookworm

ARG BUILD_ARCH=amd64
ARG BUILD_VERSION=1.10.0

LABEL io.hass.name="Range Assistant" \
      io.hass.description="Document firearms and log range days" \
      io.hass.type="addon" \
      io.hass.version="${BUILD_VERSION}" \
      io.hass.arch="${BUILD_ARCH}"

RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY app /app/app
COPY run.sh /run.sh
RUN chmod +x /run.sh \
    && mkdir -p /data

ENV DATA_DIR=/data \
    PORT=8099 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

EXPOSE 8099
CMD ["/run.sh"]
