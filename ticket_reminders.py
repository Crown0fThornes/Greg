"""Notify only the Council Members role about aging unresolved tickets."""

from collections import defaultdict
from datetime import datetime, timezone
import logging

import discord

from commands.council_recess import in_recess, send_routine
from ticket_flow import FIRST_NOTICE, OPEN, QUEUE_ID, RESOLVED, assignees
import ticket_manager as manager

PROGRESS = "ticket_reminder_progress_v1"
CHECKED_HOUR = {}
log = logging.getLogger(__name__)


async def remind(guild, ff, *, now=None):
    if guild.id != ff.guild:
        return
    now = now or datetime.now(timezone.utc)
    async with manager.ticket_lock(guild):
        resolved = manager.remember(RESOLVED) or {}
        first = manager.remember(FIRST_NOTICE) or {}
        active = {}
        for notice_id, ticket_id in (manager.remember(OPEN) or {}).items():
            if notice_id not in resolved:
                active[ticket_id] = min(active.get(ticket_id, notice_id), notice_id)
        previous = manager.remember(PROGRESS) or {}
        progress = {tid: value for tid, value in previous.items() if tid in active}
        due = []
        for ticket_id, oldest in active.items():
            anchor = min(oldest, first.get(ticket_id, oldest))
            days = (now - discord.utils.snowflake_time(anchor)).days
            stage = days // 3
            # A new intake after resolution has its own anchor and starts at day 0.
            old = progress.get(ticket_id)
            if stage > 0 and (not old or old[0] != anchor or stage > old[1]):
                due.append((ticket_id, anchor, stage, days))
        if progress != previous:
            manager.remember(PROGRESS, progress)
        if not due:
            return

        channel = await guild.fetch_channel(ff.mission_control_channel)
        role = guild.get_role(ff.leaders_role)
        if role is None or channel.permissions_for(guild.default_role).view_channel:
            log.warning("Cannot send ticket reminders: missing Council role or ticket log is not private")
            return
        if not channel.permissions_for(role).view_channel:
            log.warning("Cannot send ticket reminders: Council cannot see the ticket log")
            return
        quiet = in_recess(now)
        can_ping_role = role.mentionable or channel.permissions_for(guild.me).mention_everyone
        eligible = defaultdict(list)
        verified_members = {}
        for row in sorted(due, key=lambda item: (-item[3], item[0])):
            ticket_id, anchor, stage, _ = row
            try:
                if guild.get_channel(ticket_id) is None:
                    await guild.fetch_channel(ticket_id)
            except discord.NotFound:
                # Do not post a broken ticket link.
                progress[ticket_id] = (anchor, stage)
                manager.remember(PROGRESS, progress)
                continue
            except discord.HTTPException:
                log.warning("Could not verify unresolved ticket %s; will retry", ticket_id)
                continue
            recipients = []
            try:
                for uid in assignees(ticket_id):
                    if uid not in verified_members:
                        try:
                            member = guild.get_member(uid) or await guild.fetch_member(uid)
                        except discord.NotFound:
                            member = None
                        verified_members[uid] = member is not None and any(r.id == role.id for r in member.roles)
                    if verified_members[uid]:
                        recipients.append(uid)
            except discord.HTTPException:
                log.warning("Could not verify assignees for %s; will retry without pinging Council", ticket_id)
                continue
            if not recipients and not quiet and not can_ping_role:
                log.warning("Cannot ping the Council Members role in the ticket log")
                continue
            eligible[tuple(recipients)].append(row)

        for recipients, rows in eligible.items():
            # Keep the ping and ticket links below Discord's message length limit.
            pages = []
            for row in rows:
                if not pages or len(pages[-1]) == 15:
                    pages.append([])
                pages[-1].append(row)
            for group in pages:
                previous = progress.copy()
                for ticket_id, anchor, stage, _ in group:
                    progress[ticket_id] = (anchor, stage)
                # Keep the claim if Discord's outcome is uncertain, so restarts don't re-ping.
                manager.remember(PROGRESS, progress)
                recipient_groups = [recipients[i:i+35] for i in range(0, len(recipients), 35)] or [()]
                posted = False
                try:
                    for subset in recipient_groups:
                        ping = " ".join(f"<@{uid}>" for uid in subset) if subset else f"<@&{role.id}>"
                        users = [discord.Object(id=uid) for uid in subset] if subset else False
                        allowed = discord.AllowedMentions(everyone=False, users=users,
                                                          roles=False if subset else [role], replied_user=False)
                        lines = [f"{ping} Unresolved ticket reminder",
                                 *(f"• <#{tid}>: {days} days unresolved" for tid, _, _, days in group),
                                 f"Review or mark resolved in <#{QUEUE_ID}>."]
                        await send_routine(channel, "\n".join(lines), now=now, allowed_mentions=allowed)
                        posted = True
                except (discord.Forbidden, discord.NotFound):
                    if not posted:
                        manager.remember(PROGRESS, previous)
                    log.warning("Discord rejected a ticket reminder; will retry", exc_info=True)
                    return
                except Exception:
                    log.exception("Ticket reminder delivery is uncertain; not repeating this milestone")
                    return


async def run(client, ff, *, now=None):
    now = now or datetime.now(timezone.utc)
    guild = client.get_guild(ff.guild)
    if guild is None:
        return
    hour = int(now.timestamp()) // 3600
    if CHECKED_HOUR.get(ff.guild) == hour:
        return
    CHECKED_HOUR[ff.guild] = hour
    try:
        await remind(guild, ff, now=now)
    except Exception:
        log.exception("Ticket reminder check failed; will retry next hour")
