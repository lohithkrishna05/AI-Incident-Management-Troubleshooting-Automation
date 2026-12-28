#!/bin/sh
# Starts n8n. The first time, it also loads the workflows in this folder.
set -e
loaded=/home/node/.n8n/workflows-loaded

if [ ! -f "$loaded" ]; then
    n8n import:workflow --separate --input=/setup/workflows
    # A workflow can only be published after the ones it uses.
    for id in sendToSlack investigateIncident receiveErrors; do
        n8n publish:workflow --id="$id"
    done
    touch "$loaded"
fi

exec n8n start
