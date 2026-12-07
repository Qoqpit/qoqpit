FROM docker.io/library/node:lts-bookworm-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates git python3 tmux \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g @anthropic-ai/claude-code @github/copilot @openai/codex \
    && npm cache clean --force

ENV HOME=/home/node LANG=C.UTF-8
USER node
WORKDIR /home/node
