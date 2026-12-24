#!/bin/sh

# Turn on the workbench Claude Code policy in this container.
#
# The image carries the policy, but it is off by default because `ft workspace`
# uses the same image and keeps permission prompts. A workbench that selects
# claude-code runs this at each start. The policy is a managed-settings drop-in,
# which a cloned repository's own settings cannot override.
#
# Usage: ft-claude-policy
# Side effects: copies the policy into /etc/claude-code with sudo.

set -eu

policy="${DEV_FORTRESS_CLAUDE_POLICY_DIR:-/usr/local/share/dev-fortress/claude-policy}/managed-settings.json"
target_dir="${DEV_FORTRESS_CLAUDE_MANAGED_DIR:-/etc/claude-code/managed-settings.d}"

[ -r "${policy}" ] || { printf 'claude policy: missing %s\n' "${policy}" >&2; exit 1; }
sudo install -d -m 0755 "${target_dir}"
sudo install -m 0644 "${policy}" "${target_dir}/50-dev-fortress.json"
printf 'claude policy: bypass mode with the deny-list hook is on\n'
