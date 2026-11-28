#!/bin/sh
# Remove the account's login traces from its home on the box, after the session that runs this has ended.
#
#   ssh ... gpu-box 'sh -s' < infra/scripts/remove-login-traces.sh      (or teardown.yml's step 11)
#
# Spec: docs/specs/gpu-box-platform.md#what-the-lab-adds-to-the-box (the login traces row). Every login recreates them
# (the audio service's state, the banner marker, snapd's per-user folder), so the removal starts detached, waits 60 s
# for the session and the user's services to stop, then removes each item only while it holds nothing but the trace.
# It returns at once; nothing can check the result without a new login, which would bring them back.

setsid nohup sh -c '
sleep 60
cd "$HOME" || exit 0
[ -d .local ] && [ -z "$(find .local -mindepth 1 ! -path .local/state ! -path ".local/state/wireplumber*" | head -1)" ] && rm -rf .local
[ -d .cache ] && [ -z "$(find .cache -mindepth 1 ! -name motd.legal-displayed | head -1)" ] && rm -rf .cache
[ -d snap ] && [ -z "$(find snap -mindepth 1 ! -path "snap/snapd-desktop-integration*" | head -1)" ] && rm -rf snap
[ -f .sudo_as_admin_successful ] && [ ! -s .sudo_as_admin_successful ] && rm -f .sudo_as_admin_successful
[ -d .ansible ] && [ -z "$(find .ansible -mindepth 1 ! -path ".ansible/tmp*" | head -1)" ] && rm -rf .ansible
' >/dev/null 2>&1 </dev/null &
echo "login traces: removal scheduled in 60 s, after this session ends"
