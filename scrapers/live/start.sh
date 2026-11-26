#!/bin/sh
# The live browser's container (docs/BROWSER_SESSIONS.md): a virtual screen, its stream on the
# container's own loopback, a websocket bridge to that stream for the compose network, then the
# command (the `browser` queue's Celery worker), whose crawls and profile sessions draw on it.
#
# Reachable only through the app: x11vnc listens on 127.0.0.1 inside the container, so it has
# no password; websockify listens on port 6080 of the compose network, and docker-compose.yml
# publishes no port for it. The dev server proxies /live-browser/socket to it and refuses any
# upgrade whose Origin or Host is not the app's own (frontend/vite.config.ts).
set -eu

export DISPLAY=:99
# The size backend/apps/listings/live_browser.py gives the owner's Chromium window.
SCREEN=1366x900

# The managed Chromium policy (what the browser may open; no downloads, password manager,
# autofill or sign-in), written where Playwright's Chromium reads it. Checked in this image
# (Playwright 1.65, chromium-1255, arm64): /etc/opt/chrome_for_testing is the folder it reads;
# /etc/chromium is written too, for a build that reads that one instead. Written before any
# Chromium starts. Every browser here reads it, the scans' too; it blocks nothing a scan needs,
# and DevTools stay on (Playwright drives the browser through them; devtools:// pages are
# blocked).
for dir in /etc/chromium/policies/managed /etc/opt/chrome_for_testing/policies/managed; do
  mkdir -p "$dir"
  cp /app/live/chromium-policy.json "$dir/nt-live-browser.json"
done

# Kept running: each comes back by itself if it ever exits.
keep() {
  while true; do
    "$@" >/dev/null 2>&1 || true
    sleep 1
  done
}

rm -f /tmp/.X99-lock /tmp/.X11-unix/X99
keep Xvfb :99 -screen 0 "${SCREEN}x24" -nolisten tcp &
i=0
until [ -e /tmp/.X11-unix/X99 ]; do
  i=$((i + 1))
  if [ "$i" -gt 100 ]; then echo "The virtual screen did not start." >&2; exit 1; fi
  sleep 0.1
done
keep x11vnc -display :99 -localhost -rfbport 5900 -nopw -forever -shared -quiet &
keep websockify 0.0.0.0:6080 127.0.0.1:5900 &

exec "$@"
