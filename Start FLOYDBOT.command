#!/bin/zsh
cd "${0:A:h}" || exit 1
FLOYDBOT_PYTHON=/opt/homebrew/bin/python3
[[ -x "$FLOYDBOT_PYTHON" ]] || FLOYDBOT_PYTHON=$(command -v python3)
if ! /usr/bin/curl --silent --fail http://127.0.0.1:8795/ >/dev/null; then
  mkdir -p "$HOME/.floydbot"
  nohup "$FLOYDBOT_PYTHON" -m floydbot.server >"$HOME/.floydbot/server.log" 2>&1 &
  for attempt in {1..30}; do
    /usr/bin/curl --silent --fail http://127.0.0.1:8795/ >/dev/null && break
    sleep 0.2
  done
fi
/usr/bin/open http://127.0.0.1:8795/
