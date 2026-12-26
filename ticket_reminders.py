"""Send one targeted reminder per unresolved ticket on its anniversaries."""

from datetime import datetime, timezone
import logging

import discord

from ticket_flow import FIRST_NOTICE, INTAKES, OPEN, QUEUE_ID, RESOLVED, assignees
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
        intakes = manager.remember(INTAKES) or {}
        first_notices = manager.remember(FIRST_NOTICE) or {}
        active = {}
        for notice_id, ticket_id in (manager.remember(OPEN) or {}).items():
            if notice_id not in resolved:
                active[ticket_id] = min(active.get(ticket_id, notice_id), notice_id)
        previous = manager.remember(PROGRESS) or {}
        progress = {tid: value for tid, value in previous.items() if tid in active}
        due = []
        for ticket_id, notice_id in active.items():
            # Use the original unresolved card, even if migration re-posted it.
            # If a fresh intake reused an existing card, its new details reset
            # the clock. A Discord channel can outlive any number of tickets.
            anchor = max(first_notices.get(ticket_id) or notice_id,
                         intakes.get(ticket_id, {}).get("details_id") or 0)
            days = (now - discord.utils.snowflake_time(anchor)).days
            if days < 3:
                continue
            stage = days // 3
            old = progress.get(ticket_id)
            # Ignore progress from an older ticket in the same Discord channel.
            if old and old[0] >= anchor and old[1] >= stage:
                continue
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
        can_ping_role = role.mentionable or channel.permissions_for(guild.me).mention_everyone
        verified_members = {}
        for row in sorted(due, key=lambda item: (-item[3], item[0])):
            ticket_id, anchor, stage, days = row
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
            if not recipients and not can_ping_role:
                log.warning("Cannot ping the Council Members role in the ticket log")
                continue
            # Each due ticket has its own message. Reserve the milestone before
            # sending so an ambiguous delivery does not cause a repeat ping.
            previous_milestone = progress.get(ticket_id)
            progress[ticket_id] = (anchor, stage)
            manager.remember(PROGRESS, progress)
            recipients = sorted(set(recipients))
            if len(recipients) > 75:
                log.warning("Too many assignees to mention in one ticket reminder: %s", ticket_id)
                recipients = recipients[:75]
            ping = " ".join(f"<@{uid}>" for uid in recipients) if recipients else f"<@&{role.id}>"
            allowed = discord.AllowedMentions(
                everyone=False,
                users=[discord.Object(id=uid) for uid in recipients] if recipients else False,
                roles=False if recipients else [role],
                replied_user=False,
            )
            milestone = stage * 3
            age = f" (now {days} days unresolved)" if days != milestone else ""
            content = (f"{ping} Day {milestone} reminder for <#{ticket_id}>{age}.\n"
                       f"Review or mark it resolved in <#{QUEUE_ID}>.")
            try:
                await channel.send(content, allowed_mentions=allowed)
            except (discord.Forbidden, discord.NotFound):
                if previous_milestone is None:
                    progress.pop(ticket_id, None)
                else:
                    progress[ticket_id] = previous_milestone
                manager.remember(PROGRESS, progress)
                log.warning("Discord rejected ticket reminder %s; will retry", ticket_id)
            except Exception:
                log.exception("Ticket reminder delivery is uncertain; not repeating this milestone")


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
