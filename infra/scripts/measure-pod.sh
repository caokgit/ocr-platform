#!/usr/bin/env bash
# Sample one pod's cgroup every 5 s for up to $3 s: working set (current minus inactive file), anonymous, memory.peak;
# the box's MemAvailable and memory pressure; scale the Deployment $2 to 0 if pressure avg10 exceeds 10.
# (docs/specs/serving.md#decisions, row 19). From the laptop, the pod's uid from kubectl:
#   ssh -F .scratch_ssh/config $BOX "bash -s <pod-uid> <deployment> <seconds>" < infra/scripts/measure-pod.sh | python3 tools/mask.py
# A file /tmp/lab-measure-stop on the box ends it early.
uid=$1; dep=$2; secs=${3:-1800}
k() { sudo -n /usr/local/bin/k3s kubectl "$@"; }
end=$(( $(date +%s) + secs )); g=""; maxws=0; maxanon=0
while [ "$(date +%s)" -lt "$end" ]; do
  [ -z "$g" ] && g=$(find /sys/fs/cgroup/kubepods.slice -maxdepth 3 -type d -name "*pod$(echo $uid | tr - _).slice" | head -1)
  p=$(awk '/^some/ {sub("avg10=","",$2); print $2}' /proc/pressure/memory); a=$(awk '/^MemAvailable/ {print int($2/1024)}' /proc/meminfo)
  if [ -n "$g" ] && [ -f "$g/memory.current" ]; then
    cur=$(cat $g/memory.current); inact=$(awk '/^inactive_file /{print $2}' $g/memory.stat); anon=$(awk '/^anon /{print $2}' $g/memory.stat)
    ws=$(( (cur-inact)>>20 )); an=$((anon>>20)); pk=$(( $(cat $g/memory.peak)>>20 ))
    [ $ws -gt $maxws ] && maxws=$ws; [ $an -gt $maxanon ] && maxanon=$an
    echo "$(date +%H:%M:%S) pressure10 $p avail $a | pod ws $ws anon $an current $((cur>>20)) peak $pk | max ws $maxws anon $maxanon"
  else
    echo "$(date +%H:%M:%S) pressure10 $p avail $a | pod cgroup not found yet"
  fi
  if awk -v p="$p" 'BEGIN {exit !(p > 10)}'; then echo "STOP: pressure $p above 10: $dep to 0"; k scale deployment/$dep -n lab-serve --replicas=0; break; fi
  [ -f /tmp/lab-measure-stop ] && { rm -f /tmp/lab-measure-stop; echo "ended by request"; break; }
  sleep 5
done
echo "max working set $maxws MiB, max anonymous $maxanon MiB"
