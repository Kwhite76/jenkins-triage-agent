# Layer: Evals and tests.
#
# Everything needed to run the tests and evals, so nothing is installed on your
# PC. The repo itself is not copied in: setup.ps1 mounts it at /repo, so edits
# count at once, without a rebuild.
FROM node:22-bookworm-slim

# Python runs the harness. Git is there because Claude Code looks for it. Groovy
# runs the Jenkins pipeline tests, and Debian has the version that Jenkins uses.
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv git ca-certificates groovy \
    && rm -rf /var/lib/apt/lists/*

# Must match "version" in config/triage.json. The runner refuses any other.
ARG CLAUDE_VERSION
RUN npm install -g "@anthropic-ai/claude-code@${CLAUDE_VERSION}"

# The same Python packages that CI uses, plus the test runner.
COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv /venv \
    && /venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt "pytest>=8,<10" pyyaml

# No .pyc files, because they would land in the Windows folder.
# With GROOVY_LIB set, the pipeline tests fail instead of being skipped.
ENV PATH="/venv/bin:${PATH}" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 GROOVY_LIB=/usr/share/groovy/lib

# Run as an ordinary user, not as root.
USER node
WORKDIR /repo
