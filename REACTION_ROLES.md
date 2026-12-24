# Reaction roles

Greg uses the existing Friendly Farmers reaction-role panel and its existing
configuration channel. A rule is still a message of the form
`message_id emoji role_id`, written by a current member who can manage that
role. Custom emoji are matched by ID so renaming them does not break a rule.
Malformed rules and webhook messages are ignored. Greg must be able to read
both channels and manage the configured roles. Managed roles, roles above
Greg in the hierarchy, and roles with guild-wide moderation or administration
permissions are not eligible.

Greg grants missing roles as members react. Startup and a background pass every
15 minutes catch reactions received while offline and missed grants. Each pass
fetches each configured panel message once and changes only missing roles;
ordinary reactions elsewhere do not trigger a scan. The existing privileged
`$update_reaction_roles` command runs the same repair immediately if needed.

## Clear a role post

Greg adds ❌ to each configured role post at startup and during the repair
pass. Click it to clear your own reactions and remove roles offered by that
post, even if staff granted them without a reaction. A role stays if you still
have a qualifying reaction on another configured post. Other people's
reactions and roles, and roles unrelated to the post, are untouched.

Greg needs Manage Messages in the panel to remove another person's reactions.
It clears your ❌ last so interruptions can be retried. Simply removing an
ordinary reaction is not a revoke command. No scheduled status messages are
posted for this job.
