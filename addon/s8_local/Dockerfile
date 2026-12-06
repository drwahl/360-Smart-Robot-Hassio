ARG BUILD_FROM=ghcr.io/home-assistant/amd64-base-debian:bookworm
FROM ${BUILD_FROM}

# The build context is the REPOSITORY ROOT, so the image contains exactly the commit it was
# built from (no `git clone` of a branch at build time):
#
#   docker buildx build -f addon/s8_local/Dockerfile \
#     --build-arg BUILD_FROM=ghcr.io/home-assistant/amd64-base-debian:bookworm .
#
# Shared by the stable (addon/s8_local) and dev (addon/s8_local_dev) add-ons; CI
# (.github/workflows/build.yml) builds both from this file. Only the pinned upstream
# cn360-proxy commit is fetched from the network (scripts/apply-proxy-patches.sh).
ARG MITMPROXY_VERSION=11.0.2
ARG BUILD_ARCH=amd64
ARG BUILD_VERSION=local
ARG BUILD_REF=unknown

ENV PYTHONUNBUFFERED=1 \
    LANG=C.UTF-8

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3 python3-pip python3-pil git ca-certificates iptables iproute2 \
 && pip3 install --no-cache-dir --break-system-packages "mitmproxy==${MITMPROXY_VERSION}" \
 && rm -rf /var/lib/apt/lists/*

COPY bridge/ /tmp/s8/bridge/
COPY proxy-patches/ /tmp/s8/proxy-patches/
COPY scripts/apply-proxy-patches.sh scripts/s8_addons.py /tmp/s8/scripts/
COPY addon/s8_local/run.sh /run.sh
COPY addon/s8_local/s8-iptables.sh /s8-iptables.sh
COPY addon/s8_local/s8-lib.sh /s8-lib.sh

RUN set -eu; \
    /tmp/s8/scripts/apply-proxy-patches.sh /opt/cn360-proxy; \
    pip3 install --no-cache-dir --break-system-packages -r /opt/cn360-proxy/python/requirements.txt; \
    mkdir -p /opt/s8-bridge; \
    cp /tmp/s8/bridge/*.py /tmp/s8/bridge/*.json /opt/s8-bridge/; \
    rm -f /opt/s8-bridge/test_*.py; \
    printf '%s %s\n' "${BUILD_VERSION}" "${BUILD_REF}" > /opt/s8-bridge/BUILD_INFO; \
    rm -rf /opt/cn360-proxy/.git /tmp/s8; \
    chmod a+x /run.sh /s8-iptables.sh

LABEL io.hass.type="addon" \
      io.hass.arch="${BUILD_ARCH}" \
      io.hass.version="${BUILD_VERSION}" \
      org.opencontainers.image.source="https://github.com/drwahl/360-Smart-Robot-Hassio" \
      org.opencontainers.image.revision="${BUILD_REF}"

CMD [ "/run.sh" ]
