#!/bin/sh
# Starts n8n. When the files in the workflows folder are new or changed, it loads them
# first. That replaces changes made to these workflows in the n8n editor.
set -e
loaded=/home/node/.n8n/workflows-loaded
version=$(cat /setup/workflows/*.json | md5sum)

if [ "$(cat "$loaded" 2>/dev/null)" != "$version" ]; then
    n8n import:workflow --separate --input=/setup/workflows
    # A workflow can only be published after the ones it uses.
    for id in sendToSlack investigateIncident receiveErrors; do
        n8n publish:workflow --id="$id"
    done
    echo "$version" > "$loaded"
fi

exec n8n start
