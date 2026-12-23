# One image per service: docker build --target <service> .
# "--target test" builds everything and runs every test.

FROM debian:trixie-slim AS build
ARG BLOOD_VERSION=0.0.19
ARG BLOOD_SHA256=1ed9c1a22f26a5de04901a0cd2ac4e5dc86fc74dc1151231d30cc01f88a1b9c8
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates clang curl git lld \
 && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL -o /tmp/blood.tar.gz \
      "https://github.com/anomalyco/blood/releases/download/v${BLOOD_VERSION}/blood-${BLOOD_VERSION}-linux-x86_64.tar.gz" \
 && echo "${BLOOD_SHA256}  /tmp/blood.tar.gz" | sha256sum -c - \
 && mkdir /opt/blood && tar -xzf /tmp/blood.tar.gz -C /opt/blood && rm /tmp/blood.tar.gz
ENV PATH=/opt/blood:$PATH
WORKDIR /src
COPY workspace.blood package.lock ./
COPY common common
COPY service service
COPY immich-face-to-album immich-face-to-album
COPY radicale-bridge radicale-bridge
COPY homelab-updater homelab-updater
# BLOOD_CPU=generic: without it the programs need a CPU with AVX2.
RUN blood pkg fetch \
 && mkdir build \
 && BLOOD_CPU=generic blood build face_to_album.main -o build/immich-face-to-album \
 && BLOOD_CPU=generic blood build radicale_bridge.main -o build/radicale-bridge \
 && BLOOD_CPU=generic blood build homelab_updater.main -o build/homelab-updater

FROM build AS test
RUN apt-get update \
 && apt-get install -y --no-install-recommends openssl procps python3-venv tzdata \
 && rm -rf /var/lib/apt/lists/*
COPY requirements-test.txt /tmp/
RUN python3 -m venv /venv && /venv/bin/pip install -q --no-cache-dir -r /tmp/requirements-test.txt
ENV PATH=/venv/bin:$PATH
RUN blood check && blood test
RUN pytest -q immich-face-to-album/tests && pytest -q radicale-bridge/tests && pytest -q homelab-updater/tests

# No shell or package manager; brings glibc, CA certificates and tzdata.
FROM gcr.io/distroless/base-debian13 AS immich-face-to-album
COPY --from=build /src/build/immich-face-to-album /usr/local/bin/
# The state file defaults to $HOME/.config/immich-face-to-album/state.json: mount /data to keep it.
ENV HOME=/data
USER 568:568
ENTRYPOINT ["immich-face-to-album"]

FROM gcr.io/distroless/base-debian13 AS radicale-bridge
COPY --from=build /src/build/radicale-bridge /usr/local/bin/
USER 568:568
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s --start-period=10s CMD ["radicale-bridge", "--health"]
ENTRYPOINT ["radicale-bridge"]

# Debian rather than distroless for the ssh client.
FROM debian:trixie-slim AS homelab-updater
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends ca-certificates openssh-client \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 568 apps \
 && useradd --system --uid 568 --gid 568 --no-create-home apps \
 && install -d -o apps -g apps /data
COPY --from=build /src/build/homelab-updater /usr/local/bin/
USER 568:568
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s --start-period=10s CMD ["homelab-updater", "--health"]
ENTRYPOINT ["homelab-updater"]
