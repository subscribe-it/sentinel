package sentinel.agent

import rego.v1

# Default deny.
default allow_proposal := false

default allow_auto := false

proposal_actions := {"block_ip_temporary", "disable_plugin", "rotate_admin_passwords", "notify_owner"}

auto_actions := {"block_ip_temporary", "notify_owner"} # reversible only

allow_proposal if {
	input.agent.autonomy in {"propose_only", "auto_safe"}
	input.action in proposal_actions
}

allow_auto if {
	input.agent.autonomy == "auto_safe"
	input.action in auto_actions
	input.action_params.duration_minutes <= 60
}
