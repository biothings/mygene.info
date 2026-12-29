#!/bin/sh
# Runs `biothings-cli hub` against the production hub.
# Without --url the CLI uses localhost:7080, which may be another hub, so stop when the address isn't set.
: "${MYGENE_HUB_URL:?is not set: it is the address of the production hub, see SKILL.md}"
# Older versions of biothings, the only ones for Python 3.10, have no `hub` command
exec uvx --python '>=3.11' --from 'biothings[cli]>=1.3.1' biothings-cli hub --url "$MYGENE_HUB_URL" "$@"
