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

This preserves the original grant-only behavior: undoing a reaction does not
revoke a role. Greg never removes manually assigned roles or posts a scheduled
status message for this job.
