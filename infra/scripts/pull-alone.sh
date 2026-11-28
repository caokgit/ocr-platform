#!/usr/bin/env bash
# Pull one image into k3s's store alone, the memory pressure watched every 5 s (the pull killed above $2 %),
# then pin it (docs/specs/serving.md#decisions, row 19). From the laptop:
#   ssh -F .scratch_ssh/config $BOX "bash -s <image> <stop-pressure>" < infra/scripts/pull-alone.sh | python3 tools/mask.py
img=$1; stop=${2:-10}
repo=${img%@*}; digest=${img#*@}; case "${repo##*/}" in *:*) repo=${repo%:*};; esac; ref="$repo@$digest"
cg=/sys/fs/cgroup/system.slice/k3s.service
r0=$(systemctl show k3s -p NRestarts --value)
echo "$(date +%H:%M:%S) start: avail $(awk '/^MemAvailable/ {print int($2/1024)}' /proc/meminfo) MiB, k3s $(( $(cat $cg/memory.current) >> 20 )) MiB, swap used $(awk '/^SwapTotal/ {t=$2} /^SwapFree/ {f=$2} END {print int((t-f)/1024)}' /proc/meminfo) MiB"
sudo -n /usr/local/bin/k3s crictl pull "$img" > /tmp/lab-pull.out 2>&1 &
pid=$!; maxp=0; mink=999999; maxk=0
while kill -0 $pid 2>/dev/null; do
  p=$(awk '/^some/ {sub("avg10=","",$2); print $2}' /proc/pressure/memory)
  a=$(awk '/^MemAvailable/ {print int($2/1024)}' /proc/meminfo); k=$(( $(cat $cg/memory.current) >> 20 ))
  [ "$a" -lt "$mink" ] && mink=$a; [ "$k" -gt "$maxk" ] && maxk=$k
  awk -v p="$p" -v m="$maxp" 'BEGIN {exit !(p > m)}' && maxp=$p
  echo "$(date +%H:%M:%S) pressure10 $p avail $a k3s $k"
  if awk -v p="$p" -v s="$stop" 'BEGIN {exit !(p > s)}'; then
    echo "STOP: pressure $p above $stop: the pull killed"; sudo -n pkill -f "crictl pull $img"; sleep 2; break
  fi
  sleep 5
done
wait $pid; rc=$?
echo "$(date +%H:%M:%S) pull exit $rc: $(tail -1 /tmp/lab-pull.out); max pressure10 $maxp, min avail $mink MiB, k3s max $maxk MiB (memory.peak since its start $(( $(cat $cg/memory.peak) >> 20 )) MiB); k3s restarts during the pull: $(( $(systemctl show k3s -p NRestarts --value) - r0 ))"
rm -f /tmp/lab-pull.out
[ "$rc" = 0 ] || exit 1
sudo -n /usr/local/bin/k3s ctr -n k8s.io images label "$ref" io.cri-containerd.pinned=pinned >/dev/null
echo "pinned: $(sudo -n /usr/local/bin/k3s crictl inspecti "$ref" | grep -m1 '"pinned"' | tr -d ' ,')"
