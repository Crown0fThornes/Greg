# Dynamic ticket categories

`ticket_manager.py` reconciles saved IDs against live channel listings during
maintenance. Opening tickets uses cached ticket categories and their children,
fetching only known category IDs missing from the cache. Deleted IDs are pruned; absence of an archive
category does not prevent opening a ticket. The old archive IDs are migration
hints rather than mandatory fetch targets. Matching `closed-tickets-N` and
`open-tickets-N` overflow categories are discovered automatically.

Ticket opening/reopening checks active open-ticket categories for duplicates
and searches only closed-ticket categories for an archived ticket,
then chooses an open category with room. Archived tickets reuse any closed
category with fewer than 50 child channels. A new overflow category is created
only when necessary and copies the existing ticket-category overwrites. If all
categories of that kind are missing, the other ticket category type supplies the
permission template. If neither private ticket category exists, Greg raises a
clear error instead of creating a category with unspecified permissions.

Creation/restoration, archive moves and empty-category cleanup are coordinated
with a per-guild lock. Cleanup uses fresh channel listings, checks emptiness again
immediately before deletion and removes only managed overflow categories. It
retains one base category of each type as a permission template. Any child channel,
not just text channels, prevents deletion. Missing categories are tolerated;
cleanup permission failures do not make an already-opened ticket fail. New ticket
channels receive the private default-role/user overwrites at creation time.

The six-hour archive and ten-hour transcript jobs now enumerate live categories.
Archive behavior remains two days of inactivity (unless the last message is
`keep`). A missing user is transcribed/deleted only after an actual Discord
NotFound response; permission/network failures do not imply departure. Existing
six-month transcription behavior remains. Empty message histories are safe.
Cleanup runs during archive/transcription maintenance, not after each ticket
opening/restoration. Opening a ticket does not fetch the server-wide channel
list, including when allocating an open category. Startup/daily recovery also
reuses the request message rather than fetching it separately for every user.

No channels/categories are changed merely by editing or testing the code. Restart
Greg to load it. Manage Channels and the existing ticket permissions are required.

## Unsupported Discord channel types

If `guild.fetch_channels()` raises `discord.InvalidData` because of an unknown
channel type, ticket discovery retries the same HTTP endpoint and constructs
supported channels individually using the installed library's channel factory.
Unsupported channels remain lightweight occupancy entries with their IDs and
parent category IDs. They count toward the 50-child capacity limit and prevent
their parent category from being deleted as empty. Unsupported channels are not
omitted from occupancy checks. Other errors, including permission/network errors
and failures parsing supported channel payloads, still propagate. Cleanup uses
the same compatible fetch for its immediate pre-delete check. This change is
confined to the ticket manager; it does not patch discord.py or core bot types.

## Missed reaction recovery

`recover_support_ticket_requests` uses the existing background-job framework
with a 24-hour interval. Its initial pass runs when those jobs start after Greg
comes online; later passes retry missed requests once per day. It reads all non-bot reactions on support
message `1033540464441303200` in the configured support request channel, matching
the live handler's behavior. Multiple reactions from one user are consolidated.

Users with no open ticket receive a new one or have their archived ticket
restored. The normal per-guild ticket lock and topic-based lookup prevent
duplicate channels, including races with live reactions. Existing open tickets
are acknowledged without repeated welcome messages or Council notifications.
Request reactions are removed only after successful opening/restoration; an
opening error leaves the request for a subsequent retry. One failed request
does not stop recovery for other users. Bots are ignored; users who have left
the server are skipped. Failure to remove a reaction does not report an already
opened ticket as failed.

Recovery also seeds Greg's own reaction with `get_code_replacement('&FF_LOGO')`,
using the existing `is_within_dates` behavior: Farmmas FF logo November 9 through
December 31 inclusive, regular FF logo from January 1. If the other seasonal
logo has Greg's own seed, only his reaction is removed; human reactions stay
available for recovery. Both logos are accepted by the live handler and the
recovery scan throughout the year. A failure to seed the logo does not prevent
pending requests from being processed.

## Sorting and the Council queue

New and user-restored tickets start with the reaction menu and ping only the
ticket opener. Selecting a type prompts them for their details. When the
opener first sends text or an attachment, Greg thanks them in the ticket
without pinging anyone. During Council recess the acknowledgment explicitly
asks for extra patience. If they write
first, Greg lists the ticket as Uncategorized and updates the same card when
they pick a type. Ticket types label the card; none route it to another
channel. Greg shows a short quote from the opener's message, without pinging
anyone in the Council queue. If quoting would widen access beyond Council and
people who can already read that ticket, the quote stays in the ticket.

The existing unresolved channel is the only queue. A startup and six-hour
maintenance pass folds tracked legacy notices into it and removes redundant
copies after writing or updating the canonical card. ✅ removes queue cards
without archiving the ticket. 🔄 restores a ticket if it was archived and
refreshes its inactivity clock; it clears the reaction from the staff member
who placed it. Both controls are Council-only. The normal two-day inactivity
archive and its `keep` exception are unchanged.

Greg checks unresolved tickets hourly. At 3, 6, 9, and each further multiple
of three days from opening, each unresolved ticket gets its own reminder in
the private staff ticket log. New intakes on reopened tickets use the new
opening; for legacy tickets without an intake menu, age starts at channel
creation. Each post links the ticket and the unresolved queue. It pings
active Council assignees if present, otherwise the Council Members role.
These mentions stay active during recess. If Greg misses an anniversary,
it posts only the latest due reminder for that ticket when it comes back.
The post names the milestone and gives the current age if late. Resolving
a ticket stops reminders even if the channel itself stays open.

Council members can react with 🙋 in the unresolved queue to assign
themselves, and remove their reaction to unassign. A ticket can have more
than one assignee. A reminder pings only its assigned Council members, or
the Council Members role if it has no current Council assignees. The 🙋
reaction is the assignment indicator; the card has no assignment footer.
The category emoji precedes each headline, including on existing cards once
maintenance refreshes them.

Ticket owners get a member-specific permission to write in their own open
ticket. Rank I remains read-only in other people's tickets. On startup and
during the existing recovery pass, Greg also repairs open Rank I-owned
tickets where the owner's permission was inherited, without overriding a
deliberate member-level denial or changing archived tickets.

## Transcripts and Rolodex

New transcripts post in <#1468436748949524633>, with the member's Discord
ID, non-notifying @ mention, username, and the transcript attached to the
same message. If the destination is public, adds readers beyond the former
transcript channel, or cannot accept the file, Greg leaves the ticket intact.
Archive and deletion timing have not changed.

In a suitable private channel, `$rolodex @member` also links to that member's
current open and archived tickets and the original messages with past
transcripts. Greg indexes existing transcript post headers and filenames
without downloading old attachments or reposting them. Links are shown
only if the requestor and everyone who can see the response can read the
source channel.
