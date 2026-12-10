#!/bin/zsh
# A relative FLOYDBOT_DATA means the folder beside where it was typed (as for install_service.py), not one in the checkout.
[[ -n "$FLOYDBOT_DATA" ]] && FLOYDBOT_DATA="${FLOYDBOT_DATA:a}"
cd "${0:A:h}/.." || exit 1
FLOYDBOT_PYTHON=/opt/homebrew/bin/python3
[[ -x "$FLOYDBOT_PYTHON" ]] || FLOYDBOT_PYTHON=$(command -v python3)
[[ -x "$PWD/.venv/bin/python" ]] && FLOYDBOT_PYTHON="$PWD/.venv/bin/python"
FLOYDBOT_PORT="${FLOYDBOT_PORT:-8815}"
export FLOYDBOT_DATA="${FLOYDBOT_DATA:-$PWD/data}"
if ! /usr/bin/curl --silent --fail "http://127.0.0.1:$FLOYDBOT_PORT/api/health" >/dev/null; then
  # An old single-profile data folder cannot be started on: this prints the migrate command and stops.
  "$FLOYDBOT_PYTHON" "$PWD/installer/install_service.py" check-data || exit 1
  mkdir -p "$FLOYDBOT_DATA"
  PYTHONPATH="$PWD/platform" nohup "$FLOYDBOT_PYTHON" -m floydbot.server --port "$FLOYDBOT_PORT" --data-dir "$FLOYDBOT_DATA" >"$FLOYDBOT_DATA/server.log" 2>&1 &
  for attempt in {1..30}; do
    /usr/bin/curl --silent --fail "http://127.0.0.1:$FLOYDBOT_PORT/api/health" >/dev/null && break
    sleep 0.2
  done
fi
/usr/bin/open -a Safari "http://127.0.0.1:$FLOYDBOT_PORT/"
