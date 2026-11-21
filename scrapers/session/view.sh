#!/bin/sh
# The session browser: a normal, headed Chromium on one source's persistent profile, in a
# virtual display, shown through noVNC. Started by `pnpm session <source> [url]`.
#
# Reachable only from the owner's machine: x11vnc listens on the container's own loopback,
# websockify (noVNC) on port 6080, which docker-compose.yml publishes on 127.0.0.1 only.
# Chromium is started directly, not through Playwright, so it is an ordinary browser the
# owner drives himself. It holds the profile lock while open, for at most
# BROWSER_SESSION_VIEW_MINUTES (default 30); a scan never opens the profile meanwhile.
set -eu

source="${1:?usage: pnpm session <source> [url]}"
url="${2:-}"
minutes="${BROWSER_SESSION_VIEW_MINUTES:-30}"
profiles="${BROWSER_PROFILES_DIR:-/profiles}"

if [ -z "$url" ]; then
  # The source's first start URL from the registry (plain Python, no Django needed).
  url="$(python -c 'import sys
from apps.listings.sources import get_source
print(get_source(sys.argv[1]).start_urls[0])' "$source")"
fi

chrome="$(python -c 'from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    print(p.chromium.executable_path)')"

export DISPLAY=:99
Xvfb :99 -screen 0 1366x900x24 -nolisten tcp >/dev/null 2>&1 &
i=0
until [ -e /tmp/.X11-unix/X99 ]; do
  i=$((i + 1))
  if [ "$i" -gt 100 ]; then echo "The virtual display did not start." >&2; exit 1; fi
  sleep 0.1
done
x11vnc -display :99 -localhost -nopw -forever -shared -quiet >/dev/null 2>&1 &
websockify --web /usr/share/novnc 6080 localhost:5900 >/dev/null 2>&1 &

cat <<EOF

Session browser for $source ($url)
  Open  http://localhost:6080/vnc.html?autoconnect=1&resize=scale
  Log in or pass the check yourself, then close the browser window (or press Ctrl-C here).
  It closes by itself after $minutes minutes.

EOF

# --no-sandbox: the container runs as root, which Chromium's sandbox refuses; the scans'
# Playwright Chromium runs the same way. It hides nothing from the site.
exec python -m realestate_spiders.browser_session hold "$source" --minutes "$minutes" -- \
  "$chrome" --user-data-dir="$profiles/$source" --no-first-run --no-default-browser-check \
  --no-sandbox --lang=lt --window-position=0,0 --window-size=1366,900 "$url"
