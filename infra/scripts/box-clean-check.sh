#!/bin/bash
# Read-only check after teardown, run as root on the box through sudo: is anything of the lab left? Prints findings only.
#
#   printf '%s\n' "$PW" | ssh -o PubkeyAuthentication=no ... $BOX "sudo -S -p '' bash -c \"\$(echo $(base64 -w0 infra/scripts/box-clean-check.sh) | base64 -d)\""
#
# Spec: docs/specs/gpu-box-platform.md#steps (checked after the run, by password). The password comes from the owner's
# private note at run time and is never printed. Its login recreates the account's login traces: run
# infra/scripts/remove-login-traces.sh after it, and log in no more.
U=${SUDO_USER:?run through sudo}; H=$(getent passwd "$U" | cut -d: -f6)
echo "## 1. lab paths (each should be absent)"
for p in /usr/local/bin/k3s /usr/local/bin/k3s-killall.sh /usr/local/bin/k3s-uninstall.sh \
  /usr/local/bin/kubectl /usr/local/bin/crictl /usr/local/bin/ctr \
  /etc/rancher /etc/kubernetes /etc/ml-lab /etc/cni /opt/cni /etc/sudoers.d/$U \
  /etc/systemd/system/k3s.service /etc/systemd/system/k3s.service.env /etc/systemd/system/k3s.service.d \
  /etc/systemd/system/var-lib-kubelet.mount /etc/systemd/system/mnt-data-k3s-server-db.mount \
  /var/lib/kubelet /var/lib/cni /var/lib/rancher /var/lib/lab-k3s-db /var/log/pods /var/log/containers \
  /run/k3s /run/flannel /run/nri /run/nvidia /run/cdi/k8s.device-plugin.nvidia.com-gpu.json /usr/libexec/kubernetes \
  /mnt/data/k3s /mnt/data/k3s-kubelet /root/.ansible /root/.kube \
  /tmp/lab-pull.out /tmp/lab-measure-stop /tmp/k3s-install.sh \
  $H/.ansible $H/.local $H/.ssh $H/.kube; do
  [ -e "$p" ] && echo "PRESENT $p"
done; echo "(end of list)"
echo "## 2. units, mounts, processes"
systemctl list-unit-files 'k3s*' 'var-lib-kubelet*' 'mnt-data-k3s*' --no-legend | sed 's/^/unit /'
grep -E 'k3s|kubelet|lab-k3s' /proc/mounts | awk '{print "mount", $2}'
pgrep -a -f 'k3s|containerd-shim-runc-v2 .*k3s|flanneld' | grep -v pgrep | awk '{print "proc", $1, $2}'
echo "## 3. network"
for l in cni0 flannel.1 kube-ipvs0; do ip link show "$l" >/dev/null 2>&1 && echo "link $l"; done
echo "iptables lines KUBE/CNI/FLANNEL: $(iptables-save 2>/dev/null | grep -cE 'KUBE-|CNI-|FLANNEL')"
echo "ip6tables lines KUBE/CNI/FLANNEL: $(ip6tables-save 2>/dev/null | grep -cE 'KUBE-|CNI-|FLANNEL')"
echo "ufw rules ml-lab or k3s ports: $(ufw status 2>/dev/null | grep -cE 'ml-lab|6443|10250|8472|10\.42\.|10\.43\.')"
echo "netns: $(ls /run/netns 2>/dev/null | grep -c cni-)"
echo "## 4. kernel (left until reboot by design)"
for m in br_netfilter vxlan xt_set ip_set udp_tunnel ip6_udp_tunnel; do [ -d /sys/module/$m ] && echo "module $m"; done
echo "apparmor cri-containerd: $(grep -c cri-containerd /sys/kernel/security/apparmor/profiles 2>/dev/null)"
echo "## 5. the account"
echo "home entries:"; ls -A --time-style=+%F -l $H | awk 'NR>1{print "  ", $6, $NF}'
echo "crontab: $(crontab -u $U -l 2>/dev/null | grep -vc '^#')"
echo "groups: $(id -nG $U)"
echo "## 6. files owned by $U outside its home (every disk, lowest priority)"
nice -n 19 ionice -c3 find / -xdev \( -path /proc -o -path /sys -o -path $H \) -prune -o -user $U -print 2>/dev/null | head -20
for m in /mnt/data /mnt/data2 /boot/efi /run /tmp; do nice -n 19 ionice -c3 find $m -xdev -user $U -print 2>/dev/null | grep -v "^$H" | head -10; done
echo "## 7. k3s-, kube- or ml-lab-named paths under /etc /usr /opt /var/lib /root (excluding Docker's and snap's)"
nice -n 19 ionice -c3 find /etc /usr /opt /var/lib /root -xdev \( -path /var/lib/docker -o -path /var/lib/snapd -o -path /usr/share \) -prune -o \( -iname '*k3s*' -o -iname 'kube*' -o -iname '*ml-lab*' -o -iname 'rancher' \) -print 2>/dev/null | head -20
echo "## done"
