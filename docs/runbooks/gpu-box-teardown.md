# GPU box teardown

Stage 8 of the [journey](README.md): when the lab ends, the shared GPU box goes back to its state before the
lab, as if the lab never existed (owner, 2026-10-30). What is removed, by which step and how each removal is
checked is the [spec's teardown inventory](../specs/gpu-box-platform.md#teardown), the single list; this page
runs it. **Run for real on 2026-11-28**, when the owner closed the lab: the box is as if the lab never existed.
Last verified: 2026-11-28 (steps 1 to 5, the save before them).

## Overview

```mermaid
flowchart LR
  f["1. footprint scan<br/>(inventory still complete?)"] --> p["2. teardown<br/>--check --diff (A10)"]
  p --> gh["owner: delete the<br/>GitHub deploy key"]
  gh --> t["3. teardown<br/>(11 steps)"]
  t --> v["4. verify: scan, baseline diff,<br/>sudo and login refused"]
  v --> o["5. outside the box:<br/>GitHub key, AI team"]
```

## Prerequisites

| Needs | Check | If not |
|---|---|---|
| Where and mode: office (`BOX=gpu-box`), or home with the VPN on (`BOX=gpu-box-relay`). Steps 1 and 2 only read; step 3 is a **Manual** mode step, shown first | | [Which mode](../../AGENTS.md#which-mode-a-session-runs-in-owner-2026-10-25) |
| The lab's work saved: nothing on the box is kept (the cluster, its images and every Secret go) | `backups/box-<date>/SHA256SUMS` exists and `sha256sum -c` passes | [Saved before teardown](../specs/gpu-box-platform.md#saved-before-teardown): `lab-up -e profile=serving`, the tunnel, then `~/.local/bin/uv run --no-project -q --python 3.12 --with boto3 python -I infra/scripts/save-before-teardown.py`, then `lab-down` (REAL 2026-11-28 12:00 to 12:01:47: `mlflow/` 144 objects, `serving/` 8, `models/` 1, the dump with 71 tables' data; 154 files, 238,915,872 bytes) |
| The baseline box check, taken before bootstrap | `ls .scratch_box/checks/*-baseline.txt` | It is the reference of step 4; without it, compare with the machine's facts in the lab's private notes |
| Login by key and passwordless sudo still in place (the teardown removes both, last) | `ssh -o BatchMode=yes -F .scratch_ssh/config $BOX 'sudo -n true && echo ok'` | [Reach the box](reach-the-box.md) |

```bash
export ANSIBLE_CONFIG=$PWD/infra/ansible/ansible.cfg ANSIBLE_HOME=$PWD/.scratch_ansible
export BOX=gpu-box        # or gpu-box-relay from home
```

## Steps

### 1. Footprint scan: is the inventory still complete?

Why: the inventory was built from evidence; anything the lab wrote since must be in it before teardown runs.
[footprint.yml](../../infra/ansible/footprint.yml) reads, at the lowest CPU and disk priority, what changed
on the box since the baseline (root disk, `/run`, `/tmp`, the top of `/mnt/data`), what acts at boot, and
the kernel state k3s changes. The full result stays in `.scratch_box/` (it names the AI team's paths).

```bash
.venv/bin/ansible-playbook infra/ansible/footprint.yml -e "since='2026-10-30 14:54'" -e label=before-teardown | python3 tools/mask.py
grep -vE '\((the system|log|the user)\)$' .scratch_box/checks/<time>-footprint-before-teardown.txt
```

Output (REAL, 2026-10-30 22:25, after `lab-down`, 14 s; the lab's lines, trimmed):

```text
## k3s's sockets outside 127.0.0.1
none (k3s stopped)
## changed since 2026-10-30 14:54 on the root disk
/etc/kubernetes/node-feature-discovery/features.d     /etc/ml-lab/argocd_deploy_ed25519{,.pub}
/etc/rancher/k3s/{config.yaml,k3s.yaml}               /etc/rancher/node/password
/etc/systemd/system/k3s.service{,.env,.d/}            /etc/systemd/system/var-lib-kubelet.mount
/etc/ufw/user.rules  /etc/ufw/user6.rules             /usr/libexec/kubernetes/kubelet-plugins/volume/exec
/usr/local/bin/{k3s,k3s-killall.sh,k3s-uninstall.sh}  /root/.ansible/...  /root/.kube/...  /home/<user>/.ansible/...
## changed since 2026-10-30 14:54 in memory filesystems (/run, /tmp, /dev/shm)
/run/cdi/k8s.device-plugin.nvidia.com-gpu.json  /run/flannel/...  /run/k3s/...  /run/nri/nri.sock  /run/nvidia/...
other users' files in /tmp and /dev/shm, not listed: 50
## /mnt/data, top two levels, changed since 2026-10-30 14:54
/mnt/data/k3s  /mnt/data/k3s-kubelet
## what acts at boot, changed since 2026-10-30 14:54
/etc/systemd/system/k3s.service{,.env,.d/}  /etc/systemd/system/var-lib-kubelet.mount
enabled at boot, k3s or lab: 0
## kernel state k3s changes
modules: br_netfilter ip6_udp_tunnel ip_set iptable_filter iptable_nat nf_conntrack overlay udp_tunnel vxlan xt_set
net.ipv4.conf.all.forwarding = 1 ... nf_conntrack_max = 917504 ... tcp_timeout_established = 86400
ipsets KUBE-*: 12
apparmor cri-containerd profile: 1
```

Check: every path listed is a row of the [inventory](../specs/gpu-box-platform.md#teardown). A path that is
not: find out when it was created (`stat -c %w`) and what uses it; if the lab made it, add its row (and a
teardown step) before going on. On 2026-10-30 that is how `/usr/libexec/kubernetes`, `/run/nri` and
`/root/.kube` joined the inventory, and how `/run/netns` (created at 10:44, before the lab) was left out.
At the real teardown (REAL, 2026-11-28 12:02:50 to 12:03:19, after `lab-down`, 29 s): 37,540 lines, a month of every
user's changes; every lab path an inventory row (2b's and 3a's included: `/var/lib/lab-k3s-db`,
`mnt-data-k3s-server-db.mount`, `k3s.service.d/db-mount.conf`); `/run/nvidia-persistenced` the driver's own (the box
rebooted on 2026-11-11 13:09:09, so all of `/run` was newer than the baseline); at boot "k3s or lab: 0"; `KUBE-*`
ipsets 36.
If you see other users' file names in the session: the scan listed more than the lab's paths
([row](../known-failure-modes.md), 2026-10-30, container names).

### 2. Preview the teardown (acceptance A10)

Why: see every removal, and that nothing of the AI team's is touched. [teardown.yml](../../infra/ansible/teardown.yml)
runs the spec's 11 steps; in check mode the pause, the ipset cleanup, the module unloading and the final checks are
skipped (commands cannot run in a preview; the uninstall, guarded by `removes:`, is predicted from that
file), and every removal is only reported.

```bash
.venv/bin/ansible-playbook infra/ansible/teardown.yml --check --diff | python3 tools/mask.py
```

Output (REAL, 2026-10-30 22:27, home with the VPN on; trimmed to the task results):

```text
TASK [Step 1, revoke at the server first, delete Argo CD's deploy key on GitHub ...]   skipping (check mode)
TASK [Step 2, destroy kube-router's KUBE-* ipsets (with k3s's own ipset tool, ...)]    skipping (check mode)
TASK [Step 3, k3s's own uninstall (binary, scripts, unit, /etc/rancher/k3s, ...)]      changed
TASK [Step 4, what k3s's scripts leave ...]   changed: /etc/rancher, /var/log/pods, /var/log/containers,
                                                       /var/run/cdi/k8s.device-plugin.nvidia.com-gpu.json
TASK [Step 4, remove the GPU Operator's host folders, the kubelet's empty plugin folders and the NRI socket ...]
                                              changed: /etc/kubernetes, /run/nvidia, /usr/libexec/kubernetes, /run/nri
TASK [Step 5, the lab's systemd files and the kubelet's folder on /mnt/data]
                                              changed: var-lib-kubelet.mount, k3s.service.d, /mnt/data/k3s-kubelet
TASK [Step 6, the lab's ufw allows]           changed: 10.42.0.0/16, 10.43.0.0/16
TASK [Step 6, the lab's ufw denies (IPv4 and IPv6)]   changed: 6443/tcp, 10250/tcp, 8472/udp, for 0.0.0.0/0 and ::/0
TASK [Step 7, Argo CD's key pair, Ansible's and kubectl's caches in root's home]
                                              changed: /etc/ml-lab, /root/.ansible, /root/.kube
TASK [Step 8, unload the kernel modules the lab loaded, ...]   skipping (check mode)
PLAY [Box check (read-only)]                  (step 9)
TASK [Step 10, passwordless sudo (D13)]       changed: /etc/sudoers.d/<user>  "state": "file" → "absent"
TASK [Step 11, Ansible's folder in the account's home]   changed
TASK [Step 11, the laptop's login, last (owner, 2026-10-30), the whole ~/.ssh if it holds only the lab's key]
                                              changed (~/.ssh holds only authorized_keys, with only
                                              "ml-lab laptop to gpu-box")
PLAY RECAP
box : ok=28   changed=10   unreachable=0    failed=0    skipped=9
```

At the real teardown (REAL, 2026-11-28 12:03:54 to 12:04:51, home with the VPN on): `box : ok=35 changed=10
unreachable=0 failed=0 skipped=14`, step 5 now also listing `mnt-data-k3s-server-db.mount` and `/var/lib/lab-k3s-db`.

Check: `failed=0`; every removal is an inventory row; no Docker, containerd, driver, toolkit or AI team path
or ufw rule appears. `~/.ssh` goes whole because `ssh-copy-id` created it for the lab (2026-10-23 15:52:31)
and it holds nothing else; if anything else appears there by then, only the lab's key line goes.

### 3. Teardown (when the lab ends)

Why: the box back to its pre-lab state. Shown to the owner first (step 2's output), then run in Manual mode.
The play stops after `lab-down` and waits:

1. **The owner deletes the deploy key** on GitHub (see below for a run without a terminal): the repo's Settings → Deploy keys → "ml-lab argocd
   read-only" → Delete; then presses Enter. Revoking at the server comes first.
2. The playbook goes on through steps 2 to 11, and lists what the kernel keeps until the next reboot.

```bash
.venv/bin/ansible-playbook infra/ansible/teardown.yml | python3 tools/mask.py
```

**Without a terminal (an agent's shell, stdin `/dev/null`) the pause does not wait**: Ansible prints `[WARNING]: Not
waiting for response to prompt as stdin is not interactive` and goes on. So in that case the owner deletes the key
**before** the run, and its refusal is checked from the box with the key's own private half, which step 7 removes
(the laptop's token cannot list deploy keys: `HTTP 403 Resource not accessible by personal access token`, 2026-11-28):

```bash
ssh -F .scratch_ssh/config $BOX 'sudo -n ssh -i /etc/ml-lab/argocd_deploy_ed25519 -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -T git@github.com' 2>&1 | python3 tools/mask.py
```

Output (REAL, 2026-11-28 12:18, home with the VPN on): `git@github.com: Permission denied (publickey).` (exit 255;
before the deletion GitHub answers `Hi caokgit/ocr-platform! You've successfully authenticated`).
If you see `Host key verification failed`: a second `StrictHostKeyChecking` was given; ssh keeps the first value.

Output of the run (REAL, 2026-11-28 12:18:19 to 12:22:32, home with the VPN on; trimmed to the task results):

```text
TASK [Step 1, revoke at the server first, ...]   [WARNING]: Not waiting for response to prompt as stdin is not interactive
TASK [Step 2, destroy kube-router's KUBE-* ipsets ...]                       changed
TASK [Step 2b, unmount k3s's database folder ...]                            ok
TASK [Step 3, k3s's own uninstall ...]                                       changed
TASK [Step 4, what k3s's scripts leave ...]      changed: /etc/rancher, /var/log/pods, /var/log/containers,
                                                          /var/run/cdi/k8s.device-plugin.nvidia.com-gpu.json
TASK [Step 4, remove the GPU Operator's host folders ...]   changed: /etc/kubernetes, /run/nvidia, /usr/libexec/kubernetes, /run/nri
TASK [Step 5, the lab's systemd files ...]       changed: var-lib-kubelet.mount, mnt-data-k3s-server-db.mount,
                                                          k3s.service.d, /mnt/data/k3s-kubelet, /var/lib/lab-k3s-db
TASK [Step 6, the lab's ufw allows]              changed: 10.42.0.0/16, 10.43.0.0/16
TASK [Step 6, the lab's ufw denies (IPv4 and IPv6)]   changed: 6443/tcp, 10250/tcp, 8472/udp for 0.0.0.0/0 and ::/0
TASK [Step 7, Argo CD's key pair, ...]           changed: /etc/ml-lab, /root/.ansible, /root/.kube
TASK [What the kernel keeps until the next reboot]
    "unloaded br_netfilter", "unloaded vxlan", "unloaded xt_set",
    "kept ip_set (in use, until the next reboot)", "removed the cri-containerd AppArmor profile"
TASK [Summary]   "k3s: unit inactive, at boot not-found, processes 0", "disk /mnt/data: 148G free",
                 "saved: .scratch_box/checks/2026-11-28-1222-teardown.txt"
TASK [Step 10, passwordless sudo (D13)]          changed
TASK [Step 10, check, sudo now asks for a password]   ok
TASK [Step 11, Ansible's folder ...], [Step 11, ~/.local ...], [Step 11, the laptop's login, last ...]   changed
TASK [Step 11, check from the laptop, the key login is refused]   ok
box : ok=43   changed=14   unreachable=0    failed=0    skipped=6
```

The login ends with it: after step 11 the laptop can no longer log in by key, so step 4 below runs from the laptop
and the saved box check.

### 4. Verify: the lab never existed

| Check | How | Expected (REAL, 2026-11-28) |
|---|---|---|
| Nothing of the lab on disk, in `/run`, at boot | Step 3's own box check (step 9 of the playbook), its `k3s footprint` and boot lines, diffed with the baseline | k3s's binary, `/etc/rancher/k3s`, `/mnt/data/k3s`, `/mnt/data/k3s-kubelet`, `/var/lib/kubelet`, `/run/k3s` absent; 0 iptables rules, 0 pod network spaces, 0 lab links; "enabled at boot, k3s or lab: 0". The rest of the diff is other users' work since 2026-10-30 (containers, a Docker bridge, ufw rules), not the lab's |
| Sudo and key login gone | The playbook's last two checks; again from the laptop | `sudo -n true` fails; `ssh -o BatchMode=yes -F .scratch_ssh/config $BOX true`: `Permission denied (publickey,password)` |
| Kernel leftovers | The playbook's "What the kernel keeps until the next reboot" | Modules still in use and the kernel settings k3s raised; the box's next reboot, whenever it comes, clears them (nothing re-applies them at boot) |
| GitHub | The repo's Deploy keys page (the owner); the key's refusal from the box before step 7 | No `ml-lab argocd read-only`; `Permission denied (publickey)` |
| Nothing left anywhere, by password (the key login is gone) | [box-clean-check.sh](../../infra/scripts/box-clean-check.sh) as root through `sudo -S`, the password read from the owner's private note inside the command and given to `ssh` by an `SSH_ASKPASS` helper, never printed; then [remove-login-traces.sh](../../infra/scripts/remove-login-traces.sh) by the same login (`'sh -s' < infra/scripts/remove-login-traces.sh`), and no login after it | Every lab path absent, 0 units, mounts, processes, iptables lines, ufw rules, pod network spaces; only `ip_set` loaded; no file of the account outside its home but its session's `/run/user/<uid>`; the lab-named matches only Go's test data and kernel headers (`book3s`). The home's login traces (`~/.local`, `~/.cache`, `~/snap`, `~/.sudo_as_admin_successful`) are recreated by this login, so the removal is scheduled 60 s after it: `login traces: removal scheduled in 60 s, after this session ends` (REAL, 2026-11-28 12:33 to 12:46; the check 7 min at idle priority) |
| The laptop | `.scratch_kube/config` (the cluster's admin certificate) and `.scratch_kube/ai-engineer` removed: `rm -f .scratch_kube/config .scratch_kube/ai-engineer`; `kind.yaml` is the AWS track's and stays | `ls .scratch_kube` lists only `kind.yaml` |

### 5. Outside the box: what the box's lab left with others

Teardown is scoped to the box (owner, 2026-10-30). Two things the box's lab left outside it:

| Where | What | Remove | Check |
|---|---|---|---|
| GitHub | Argo CD's deploy key (the box's access to the repo) | Step 3, first | The repo's Deploy keys page has no `ml-lab argocd read-only` |
| The AI team | The account's `sudo` group membership, granted for the lab (2026-10-23); their knowledge that the lab ran | Tell them the lab is removed; ask whether the group membership should go | Their answer |

The laptop's own setup (logins, tools, data) is not part of teardown; each stage's runbook has its roll back.

## Roll back

None: teardown is the lab's final step. To start again, run the journey from
[stage 2](reach-the-box.md) (the login key) and [stage 5](gpu-box-bootstrap.md).
