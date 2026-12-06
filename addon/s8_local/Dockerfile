ARG BUILD_FROM=ghcr.io/home-assistant/amd64-base-debian:bookworm
FROM ${BUILD_FROM}

# Source of the bridge, proxy patches and apply script. The HA builder only sends
# this add-on directory as build context, so the rest of the repo is cloned at
# S8_LOCAL_REF. For local development, put a checkout (or `git archive`) of the
# repo in ./src next to this Dockerfile and it is used instead of cloning.
ARG S8_LOCAL_REPO=https://github.com/drwahl/360-Smart-Robot-Hassio
ARG S8_LOCAL_REF=main
ARG MITMPROXY_VERSION=11.0.2

ENV PYTHONUNBUFFERED=1 \
    LANG=C.UTF-8

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3 python3-pip python3-pil git ca-certificates iptables iproute2 \
 && pip3 install --no-cache-dir --break-system-packages "mitmproxy==${MITMPROXY_VERSION}" \
 && rm -rf /var/lib/apt/lists/*

COPY . /tmp/addon
RUN set -eu; \
    if [ -d /tmp/addon/src/bridge ]; then cp -a /tmp/addon/src /tmp/s8; \
    else git clone --depth 1 --branch "${S8_LOCAL_REF}" "${S8_LOCAL_REPO}" /tmp/s8; fi; \
    /tmp/s8/scripts/apply-proxy-patches.sh /opt/cn360-proxy; \
    pip3 install --no-cache-dir --break-system-packages -r /opt/cn360-proxy/python/requirements.txt; \
    mkdir -p /opt/s8-bridge; \
    cp /tmp/s8/bridge/*.py /tmp/s8/bridge/*.json /opt/s8-bridge/; \
    rm -f /opt/s8-bridge/test_*.py; \
    rm -rf /opt/cn360-proxy/.git /tmp/s8; \
    cp /tmp/addon/run.sh /run.sh; chmod a+x /run.sh; rm -rf /tmp/addon

CMD [ "/run.sh" ]
