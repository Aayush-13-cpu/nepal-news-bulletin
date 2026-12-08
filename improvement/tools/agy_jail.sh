#!/bin/bash
# Run agy (Antigravity CLI) jailed to the news-channel project, as the owner allowed (2026-12-08):
# full tool permissions, but it sees only this project's files plus its own login/state kept in <project>/.agy-state/
# (git-excluded); the rest of $HOME is hidden, there is no /sys, and it gets a private network namespace (user-mode NAT
# via slirp4netns, host loopback blocked), so host IPs, interfaces and local services are invisible.
# One-time login: improvement/tools/agy_jail.sh agy   (open the printed URL, paste the code back)
set -u
P="$(dirname "$(cd "$(dirname "$0")/../.." && git rev-parse --path-format=absolute --git-common-dir)")"
HERE="$(cd "$(dirname "$0")" && pwd)"
STATE="$P/.agy-state"
mkdir -p "$STATE/cli" "$STATE/config"
printf 'nameserver 10.0.2.3\n' > "$STATE/resolv.conf"
args=(--die-with-parent --unshare-user --unshare-pid --unshare-ipc --unshare-uts --unshare-net --hostname jail
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64
  --ro-bind "$STATE/resolv.conf" /etc/resolv.conf --ro-bind /etc/ssl /etc/ssl --ro-bind /etc/ca-certificates /etc/ca-certificates
  --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf --ro-bind-try /etc/alternatives /etc/alternatives --ro-bind-try /etc/fonts /etc/fonts
  --proc /proc --dev /dev --tmpfs /tmp --tmpfs /run --tmpfs "$HOME"
  --bind "$P" "$P" --bind "$STATE/cli" "$HOME/.gemini/antigravity-cli" --bind "$STATE/config" "$HOME/.config/antigravity"
  --ro-bind "$HOME/.local/bin/agy" "$HOME/.local/bin/agy"
  --setenv HOME "$HOME" --setenv PATH "$HOME/.local/bin:/usr/bin" --chdir "$PWD" --info-fd 3)
info=$(mktemp)
bwrap "${args[@]}" bash -c 'for i in $(seq 100); do ip -o addr show tap0 2>/dev/null | grep -q inet && break; sleep 0.1; done; exec "$@"' _ "$@" 3>"$info" &
jail=$!
for i in $(seq 50); do pid=$(grep -o '"child-pid": *[0-9]*' "$info" | grep -o '[0-9]*$'); [ -n "$pid" ] && break; sleep 0.1; done
slirp4netns --configure --mtu=65520 --disable-host-loopback --userns-path=/proc/$pid/ns/user "$pid" tap0 >/dev/null 2>&1 &
net=$!
wait $jail; status=$?
kill $net 2>/dev/null; rm -f "$info"
exit $status
