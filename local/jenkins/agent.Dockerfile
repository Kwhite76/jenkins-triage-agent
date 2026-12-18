# Layer: Jenkins.
#
# The triage node: a Jenkins agent with Python, Claude Code and GitHub's MCP
# server. The server runs as a plain program here, so this container does not
# need access to Docker.
FROM node:22-bookworm-slim AS claude
# Must match "version" in config/triage.json.
ARG CLAUDE_VERSION
RUN npm install -g "@anthropic-ai/claude-code@${CLAUDE_VERSION}"

# For a throwaway Jenkins the newest version is fine. A real one should pin a digest.
FROM ghcr.io/github/github-mcp-server:latest AS github

FROM jenkins/inbound-agent:latest
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory '*'
COPY --from=claude /usr/local/ /usr/local/
COPY --from=github /server/github-mcp-server /usr/local/bin/github-mcp-server
COPY --chmod=755 start-agent.sh /usr/local/bin/start-agent
USER jenkins
ENTRYPOINT ["/usr/local/bin/start-agent"]
