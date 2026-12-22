FROM docker@sha256:050be9f76fef6484506bdafa3ff56fe4632d37dbc0c6ae961cf85be06a89da1a AS docker_cli
FROM ne1-metatron-runner:local
USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential socat zlib1g-dev gnupg \
    && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor -o /usr/share/keyrings/microsoft-archive-keyring.gpg \
    && echo "deb [arch=amd64 signed-by=/usr/share/keyrings/microsoft-archive-keyring.gpg] https://packages.microsoft.com/repos/azure-cli/ noble main" > /etc/apt/sources.list.d/azure-cli.list \
    && apt-get update && apt-get install -y --no-install-recommends azure-cli \
    && rm -rf /var/lib/apt/lists/*
ENV AZURE_EXTENSION_DIR=/opt/azure-cli-extensions
RUN az extension add --name containerapp --yes && chmod -R a+rX /opt/azure-cli-extensions
COPY --from=docker_cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/lib/docker/cli-plugins/docker-compose
USER runner
