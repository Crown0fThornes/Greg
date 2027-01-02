# Council instruction achievements

Greg discovers the Rank 1, Rank 2 and Rank 3 instruction threads under channel
`1278369017643663361`, even if they are archived. The owner
(`355169964027805698`) marks a step with ✅. All Council Members' ✅ reactions,
including the owner's, count once per marked message per member. Normal and
super reactions and Unicode presentation variants count only once. Other
reactions, non-Council members and bots do not count.

## Progress and rewards

| Instruction rank | Points per step | Current step count | Available points |
|---|---:|---:|---:|
| 1 | 1 | 7 | 7 |
| 2 | 2 | 10 | 20 |
| 3 | 3 | 10 | 30 |

| Reward | Requirement | At 57 available points |
|---|---|---:|
| 🥚 | Any completed step | 1 |
| 🐣 | 10% of available points | 6 |
| 🐤 | 25% | 15 |
| 🐥 | 40% | 23 |
| 🐔 | 70% | 40 |
| 🐓 | Every currently marked step | 57 |

Percentages round up to whole points. Steps may be completed in any order.
The owner's marker determines the live catalog; adding/removing a marked step
changes the denominator and scores next refresh. Removing a member's check
removes that step from their current score. It never revokes an awarded badge,
including a previously earned 🐓. The rooster is awarded only when all currently
marked steps are checked by that member. No award is made from an incomplete
or ambiguous catalog.

The highest earned emoji replaces the previous Council emoji in Greg's
existing non-expiring event-emoji inventory; it is independent of regular XP,
Reckoning, Counting scores and Council role/rank transitions. The Council badge
has its own space next to the ordinary three LTO emoji slots, and respects the
existing `$emojis` display choices and Invisibility Cloak. New purchases of
these six emojis through the custom nickname emoji shop are reserved, but
existing purchases aren't revoked.

## Operations

- `$councilprogress` displays the member's present weighted score, completed
  steps by rank, highest earned emoji, and next milestone. No public automatic
  messages, pings, or changes to the instruction posts.
- Existing checks are backfilled; rapid check reactions refresh together after
  a short delay, and a full reconciliation every 15 minutes repairs missed
  reactions and handles archived threads/content changes. Nickname updates
  require Greg's existing Manage Nicknames permission and role hierarchy.
  Members with protected nicknames (including the server owner) still earn
  achievement credit, even if Discord prevents Greg from editing their names.
- Grant Greg access to the parent channel and each instruction thread, including
  View Channel and Read Message History. Existing private threads also need to
  be visible to Greg. Do not grant unnecessary permissions beyond those needed.
- New steps require only the owner's ✅. To retire a step, remove the owner's
  check or delete the message. The three rank-thread names must remain
  identifiable by Rank 1, Rank 2 or Rank 3; a duplicate rank thread pauses awards.
- No live bot data, Discord messages, or nickname changes occur when running
  the unit tests.
