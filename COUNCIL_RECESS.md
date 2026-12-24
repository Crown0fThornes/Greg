# Council recess notifications

Greg uses fixed UTC−04:00 server dates. Recess includes December 21 through
January 14, and April, July and October 1 through 14. Normal notifications
resume at midnight server time on the first day back.

Routine Council and committee reminder posts stay visible. During recess
Greg prefixes them with `[Cancelled for recess]`, removes mentions, and
disables Discord notifications from the post. HK voluntary-assignee DMs are
not sent during recess; a task posted with the recess prefix does not get an
overdue follow-up, including after recess. Prior tasks with a follow-up due
during recess get a silent follow-up.

The daily assigned-ad sequence is replaced during recess by two quiet
window markers at 10 a.m. and 6 p.m. server time. These say posting is
optional, have no pings or checkmark prompts, and do not trigger follow-ups.
The usual assigned-ad sequence resumes on the first day back, with no backlog.

Use `commands.council_recess.send_routine` for new automatic reminders to
Council, Council ranks, Neighborhood Council groups, and committees.
Keep constitutional election/nomination notices, unresolved-ticket reminders,
other urgent ticket flows,
ordinary Neighbor-facing announcements and personal reminders out of this
routine path. This change does not alter Discord roles or notification
settings, and does not edit already-posted messages.
