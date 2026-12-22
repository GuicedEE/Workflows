FROM docker@sha256:050be9f76fef6484506bdafa3ff56fe4632d37dbc0c6ae961cf85be06a89da1a AS docker_cli
FROM ne1-metatron-runner:local
USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential socat zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*
COPY --from=docker_cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/lib/docker/cli-plugins/docker-compose
USER runner
