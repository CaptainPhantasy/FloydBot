#!/bin/zsh
cd "${0:A:h}" || exit 1
FLOYDBOT_PYTHON=/opt/homebrew/bin/python3
[[ -x "$FLOYDBOT_PYTHON" ]] || FLOYDBOT_PYTHON=$(command -v python3)
[[ -x "$PWD/.venv/bin/python" ]] && FLOYDBOT_PYTHON="$PWD/.venv/bin/python"
FLOYDBOT_PORT=8795
FLOYDBOT_DATA="$HOME/.floydbot"
if [[ "${PWD:t}" == *-Preview ]]; then
  FLOYDBOT_PORT=8815
  FLOYDBOT_DATA="$HOME/.floydbot-preview"
fi
if ! /usr/bin/curl --silent --fail "http://127.0.0.1:$FLOYDBOT_PORT/api/health" >/dev/null; then
  mkdir -p "$FLOYDBOT_DATA"
  nohup "$FLOYDBOT_PYTHON" -m floydbot.server --port "$FLOYDBOT_PORT" --data-dir "$FLOYDBOT_DATA" >"$FLOYDBOT_DATA/server.log" 2>&1 &
  for attempt in {1..30}; do
    /usr/bin/curl --silent --fail "http://127.0.0.1:$FLOYDBOT_PORT/api/health" >/dev/null && break
    sleep 0.2
  done
fi
/usr/bin/open -a Safari "http://127.0.0.1:$FLOYDBOT_PORT/"
