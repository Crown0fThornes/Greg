"""Ticket intake and the Council's single unresolved queue."""

from collections import defaultdict
from pathlib import Path
import json
import logging

import discord

from commands.council_recess import in_recess
import ticket_manager as manager

QUEUE_ID = 1468425305881448634
INTAKES = "ticket_intakes_v1"
OPEN = "open_tickets"
FIRST_NOTICE = "ticket_first_notice_v1"
LOCATIONS = "ticket_notice_locations_v1"
RESOLVED = "ticket_notice_cleanup_v1"
ASSIGNMENTS = "ticket_assignments_v1"
CARD_UI = "ticket_card_ui_v2"
ASSIGN_EMOJI = "🙋"
CARD_ACTIONS = "React with ✅ to resolve; 🔄 to force reopen; 🙋 to assign this ticket to me"
OLD_CARD_ACTIONS = (
    "React with ✅ to resolve; 🔄 to force reopen",
    "React with ✅ to resolve (keeps the ticket open); 🔄 to force reopen.",
)
ASSIGN_HELP = "-# React with 🙋 to assign this ticket to yourself. Remove your reaction to unassign."
OTHER = {"prompt": "Other", "emoji": "❔"}
UNCATEGORIZED = "Uncategorized"
DETAILS_ACK = "Thank you! Please be patient as we wait for an available Council Member."
RECESS_DETAILS_ACK = ("Thank you! The Council is currently on “recess”, "
                      "please be extra patient as you wait for a reply during this time.")
log = logging.getLogger(__name__)


def choices():
    source = Path(__file__).resolve().parent / "lookups" / "ticket_types.json"
    return [*json.loads(source.read_text(encoding="utf-8")), OTHER]


def member_ping(user_id):
    return discord.AllowedMentions(users=[discord.Object(id=user_id)], roles=False,
                                   everyone=False, replied_user=False)


def owner_id(channel):
    topic = getattr(channel, "topic", None)
    return int(topic) if isinstance(topic, str) and topic.isdecimal() else None


def bot_message(guild, message):
    return message.author.id == guild.me.id


def set_intake(channel_id, entry):
    entries = manager.remember(INTAKES) or {}
    entries[channel_id] = entry
    manager.remember(INTAKES, entries)


async def welcome(ticket, user):
    options = choices()
    lines = [f"<@{user.id}> Hi there! Do any of the following apply?"]
    for option in options:
        lines.append(f'{option["emoji"]} **{option["prompt"]}**.')
        if "examples" in option:
            lines.append(f'-# {option["examples"]}')
    lines.append("In any case, a Council Member will be with you when available.")
    prompt = await ticket.send("\n".join(lines), allowed_mentions=member_ping(user.id))
    set_intake(ticket.id, {"menu_id": prompt.id})
    for option in options:
        try:
            await prompt.add_reaction(option["emoji"])
        except discord.HTTPException:
            log.warning("Could not seed ticket option %s on %s", option["emoji"], ticket.id)


async def existing_welcome(ticket, user):
    entry = (manager.remember(INTAKES) or {}).get(ticket.id)
    if entry is None:
        return await welcome(ticket, user)
    if not entry.get("selected") and entry.get("menu_id"):
        url = f"https://discord.com/channels/{ticket.guild.id}/{ticket.id}/{entry['menu_id']}"
        return await ticket.send(f"<@{user.id}> Your ticket is already open. [Choose a ticket type]({url}).",
                                 allowed_mentions=member_ping(user.id))
    return await ticket.send(f"<@{user.id}> Your ticket is already open.",
                             allowed_mentions=member_ping(user.id))


async def get_queue(guild):
    channel = await guild.fetch_channel(QUEUE_ID)
    if channel.permissions_for(guild.default_role).view_channel:
        raise ValueError("The unresolved ticket queue must be private.")
    return channel


def safe_quote(message, queue, channel, ff):
    # Never widen the audience beyond existing ticket readers and Council.
    for member in queue.members:
        if member.bot:
            continue
        if not (any(role.id == ff.leaders_role for role in member.roles)
                or channel.permissions_for(member).view_channel):
            return "[Message visible in the ticket only.]"
    body = " ".join(message.content.split()) if message is not None else ""
    if not body:
        return "[Attachment only.]" if message is not None and message.attachments else "[No message preview available.]"
    body = body[:500] + ("…" if len(body) > 500 else "")
    return discord.utils.escape_mentions(discord.utils.escape_markdown(body))


def category_heading(title):
    emoji = next((option["emoji"] for option in choices() if option["prompt"] == title), OTHER["emoji"])
    return f"# {emoji} {discord.utils.escape_markdown(title)}"


def notice_text(ticket, title, quote, *, details=None):
    heading = category_heading(title)
    original = f" · [Original message]({details.jump_url})" if details is not None else ""
    return (f"{heading}\n> “{quote}”\n\n"
            f"Unresolved ticket from <@{owner_id(ticket)}> in <#{ticket.id}>{original}\n\n" +
            CARD_ACTIONS)


def remember_notice(notice, ticket_id, *, first_id=None):
    mapping = manager.remember(OPEN) or {}
    locations = manager.remember(LOCATIONS) or {}
    mapping[notice.id] = ticket_id
    locations[notice.id] = notice.channel.id
    anchors = manager.remember(FIRST_NOTICE) or {}
    anchors[ticket_id] = min(anchors.get(ticket_id, notice.id), first_id or notice.id)
    manager.remember(FIRST_NOTICE, anchors)
    manager.remember(OPEN, mapping)
    manager.remember(LOCATIONS, locations)


async def ensure_controls(notice):
    reactions = {str(r.emoji) for r in notice.reactions if r.me}
    for emoji in ("✅", "🔄", ASSIGN_EMOJI):
        if emoji not in reactions:
            try:
                await notice.add_reaction(emoji)
                reactions.add(emoji)
            except discord.HTTPException:
                log.warning("Could not seed ticket control %s on notice %s", emoji, notice.id)
    return ASSIGN_EMOJI in reactions


def assignees(ticket_id):
    return (manager.remember(ASSIGNMENTS) or {}).get(ticket_id, [])


def clean_card_text(content):
    lines = [CARD_ACTIONS if line in OLD_CARD_ACTIONS else line
             for line in content.splitlines()
             if not line.startswith("**Assigned:**") and line != ASSIGN_HELP]
    if lines:
        old_titles = [option["prompt"] for option in choices()] + [UNCATEGORIZED]
        for title in old_titles:
            if lines[0] == f"# {discord.utils.escape_markdown(title)}":
                lines[0] = category_heading(title)
                break
    return "\n".join(lines).rstrip()


async def refresh_card(card):
    ready = set(manager.remember(CARD_UI) or [])
    ready.discard(card.id)
    manager.remember(CARD_UI, sorted(ready))
    content = clean_card_text(card.content)
    if content != card.content:
        await card.edit(content=content, allowed_mentions=discord.AllowedMentions.none(), suppress=True)
    if await ensure_controls(card):
        ready.add(card.id)
        manager.remember(CARD_UI, sorted(ready))


def update_assignment(ticket_id, member_id, *, add):
    state = manager.remember(ASSIGNMENTS) or {}
    members = set(state.get(ticket_id, []))
    if (member_id in members) == add:
        return
    if add:
        members.add(member_id)
    else:
        members.remove(member_id)
    if members:
        state[ticket_id] = sorted(members)
    else:
        state.pop(ticket_id, None)
    manager.remember(ASSIGNMENTS, state)


async def write_notice(queue, ticket, title, details, ff, *, notice=None, first_id=None):
    quote = safe_quote(details, queue, ticket, ff)
    content = notice_text(ticket, title, quote, details=details)
    if notice is None:
        notice = await queue.send(content, allowed_mentions=discord.AllowedMentions.none(),
                                  suppress_embeds=True)
    elif notice.content != content:
        await notice.edit(content=content, allowed_mentions=discord.AllowedMentions.none(), suppress=True)
    remember_notice(notice, ticket.id, first_id=first_id)
    await ensure_controls(notice)
    return notice


async def on_details(context, ff):
    guild, ticket = context.guild, context.channel
    if (guild is None or guild.id != ff.guild or context.author.bot
            or owner_id(ticket) != context.author.id):
        return
    message = context.message
    if not message.content.strip() and not message.attachments:
        return
    async with manager.ticket_lock(guild):
        entry = (manager.remember(INTAKES) or {}).get(ticket.id)
        if entry is None:
            pending = manager.remember("new_tickets") or []
            if ticket.id not in pending:
                return
            entry = {}
        if entry.get("details_id"):
            return
        if not entry.get("acknowledgment_sent"):
            acknowledgment = RECESS_DETAILS_ACK if in_recess(message.created_at) else DETAILS_ACK
            try:
                await ticket.send(acknowledgment, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                log.warning("Could not acknowledge ticket details for %s", ticket.id, exc_info=True)
            else:
                entry["acknowledgment_sent"] = True
                set_intake(ticket.id, entry)
        queue = await get_queue(guild)
        previous = await existing_queue_notice(queue, ticket.id)
        notice = await write_notice(queue, ticket, entry.get("selected", UNCATEGORIZED),
                                    message, ff, notice=previous)
        entry.update(details_id=message.id, notice_id=notice.id)
        set_intake(ticket.id, entry)
        pending = manager.remember("new_tickets") or []
        if ticket.id in pending:
            manager.remember("new_tickets", [tid for tid in pending if tid != ticket.id])


async def existing_queue_notice(queue, ticket_id):
    mapping = manager.remember(OPEN) or {}
    locations = manager.remember(LOCATIONS) or {}
    for mid, tid in mapping.items():
        if tid != ticket_id or locations.get(mid, QUEUE_ID) != QUEUE_ID:
            continue
        try:
            return await queue.fetch_message(mid)
        except discord.NotFound:
            continue
    return None


def emoji_key(emoji):
    value = discord.PartialEmoji.from_str(str(emoji))
    return value.id or value.name.replace("\ufe0f", "")


async def finish_intake_menu(message, selected, member_id):
    confirmation = (f"Got it, you’re interested in {selected}! "
                    "Please drop a message letting us know how we can help.")
    try:
        await message.edit(content=confirmation, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        log.warning("Could not edit ticket menu %s", message.id, exc_info=True)
        await message.channel.send(f"<@{member_id}> {confirmation}",
                                   allowed_mentions=member_ping(member_id))
    try:
        await message.clear_reactions()
    except discord.HTTPException:
        log.warning("Could not clear reactions on ticket menu %s", message.id, exc_info=True)


async def react_to_intake(context, ff):
    guild, ticket, member = context.guild, context.channel, context.user
    if guild is None or guild.id != ff.guild or owner_id(ticket) != member.id:
        return
    selected = next((x["prompt"] for x in choices() if emoji_key(x["emoji"]) == emoji_key(context.emoji)), None)
    if selected is None:
        return
    async with manager.ticket_lock(guild):
        entry = (manager.remember(INTAKES) or {}).get(ticket.id)
        if not entry or entry.get("menu_id") != context.message.id or entry.get("selected"):
            return
        if not bot_message(guild, context.message):
            return
        await finish_intake_menu(context.message, selected, member.id)
        entry["selected"] = selected
        set_intake(ticket.id, entry)
        if entry.get("notice_id") not in (manager.remember(OPEN) or {}):
            return
        queue = await get_queue(guild)
        try:
            notice = await queue.fetch_message(entry["notice_id"])
            details = await ticket.fetch_message(entry["details_id"])
        except discord.NotFound:
            return
        await write_notice(queue, ticket, selected, details, ff, notice=notice)


def old_channels():
    return [QUEUE_ID, *(x["channel"] for x in choices() if "channel" in x)]


async def find_notice(guild, notice_id, *, first=None):
    locations = manager.remember(LOCATIONS) or {}
    order = dict.fromkeys(x for x in [locations.get(notice_id), first, *old_channels()] if x)
    for cid in order:
        try:
            channel = await guild.fetch_channel(cid)
            return await channel.fetch_message(notice_id)
        except discord.NotFound:
            continue
    return None


def forget_notices(ids):
    mapping = manager.remember(OPEN) or {}
    locations = manager.remember(LOCATIONS) or {}
    for notice_id in ids:
        mapping.pop(notice_id, None)
        locations.pop(notice_id, None)
    manager.remember(OPEN, mapping)
    manager.remember(LOCATIONS, locations)


async def delete_notice(notice):
    try:
        await notice.delete()
    except discord.NotFound:
        pass
    forget_notices([notice.id])



def queue_resolution(mapping, ticket_id, clicked):
    """Persist the decision before deleting any Discord messages."""
    locations = manager.remember(LOCATIONS) or {}
    pending = manager.remember(RESOLVED) or {}
    ids = [mid for mid, tid in mapping.items() if tid == ticket_id]
    for mid in ids:
        pending[mid] = clicked.channel.id if mid == clicked.id else locations.get(mid)
    manager.remember(RESOLVED, pending)
    forget_notices(ids)
    anchors = manager.remember(FIRST_NOTICE) or {}
    anchors.pop(ticket_id, None)
    manager.remember(FIRST_NOTICE, anchors)
    assignments = manager.remember(ASSIGNMENTS) or {}
    assignments.pop(ticket_id, None)
    manager.remember(ASSIGNMENTS, assignments)
    return ids


async def cleanup_resolved(guild, mid, *, clicked=None):
    pending = manager.remember(RESOLVED) or {}
    if mid not in pending:
        return
    try:
        notice = clicked if clicked is not None else await find_notice(guild, mid, first=pending[mid])
        if notice is not None:
            await delete_notice(notice)
        else:
            forget_notices([mid])
    except discord.HTTPException:
        log.warning("Could not delete resolved ticket notice %s; will retry", mid, exc_info=True)
        return
    pending.pop(mid, None)
    manager.remember(RESOLVED, pending)

async def react_to_queue(context, ff):
    guild, actor = context.guild, context.user
    emoji = str(context.emoji)
    if (guild is None or guild.id != ff.guild or emoji not in ("✅", "🔄", ASSIGN_EMOJI)
            or not any(role.id == ff.leaders_role for role in actor.roles)):
        return
    async with manager.ticket_lock(guild):
        mapping = manager.remember(OPEN) or {}
        message = context.message
        if not bot_message(guild, message):
            return
        if message.id in (manager.remember(RESOLVED) or {}):
            if emoji == "✅":
                await cleanup_resolved(guild, message.id, clicked=message)
            return
        ticket_id = mapping.get(message.id)
        if ticket_id is None:
            return
        if emoji == ASSIGN_EMOJI:
            if context.channel.id == QUEUE_ID:
                update_assignment(ticket_id, actor.id, add=True)
            return
        if emoji == "✅":
            # Remove the clicked post first. Legacy copies must never block it.
            ids = queue_resolution(mapping, ticket_id, message)
            await cleanup_resolved(guild, message.id, clicked=message)
            for mid in ids:
                if mid != message.id:
                    await cleanup_resolved(guild, mid)
            return
        try:
            channel = await guild.fetch_channel(ticket_id)
        except discord.NotFound:
            await delete_notice(message)
            return
        target = owner_id(channel)
        if target is None:
            return
        member = guild.get_member(target) or await guild.fetch_member(target)
        # We already hold the ticket lock. Restore permissions without starting over.
        await manager._open_ticket(None, member, guild, ff, notify_existing=False, start_intake=False)
        try:
            await message.remove_reaction(context.emoji, actor)
        except discord.HTTPException:
            log.warning("Ticket reopened, but Greg could not clear the Council reaction on %s", message.id)


async def on_assignment_removed(client, payload, ff):
    if payload.guild_id != ff.guild or payload.channel_id != QUEUE_ID or str(payload.emoji) != ASSIGN_EMOJI:
        return
    guild = client.get_guild(ff.guild)
    if guild is None or payload.user_id == guild.me.id:
        return
    async with manager.ticket_lock(guild):
        ticket_id = (manager.remember(OPEN) or {}).get(payload.message_id)
        if (ticket_id is None or payload.message_id in (manager.remember(RESOLVED) or {})
                or payload.user_id not in assignees(ticket_id)):
            return
        try:
            queue = await get_queue(guild)
            card = await queue.fetch_message(payload.message_id)
            if bot_message(guild, card):
                update_assignment(ticket_id, payload.user_id, add=False)
        except discord.HTTPException:
            log.warning("Could not refresh ticket assignment for %s", ticket_id, exc_info=True)


async def migrate_queue(guild, ff):
    """Fold previously routed cards into the single queue without reopening tickets."""
    async with manager.ticket_lock(guild):
        for mid in list(manager.remember(RESOLVED) or {}):
            await cleanup_resolved(guild, mid)
        resolved = manager.remember(RESOLVED) or {}
        mapping = {mid: tid for mid, tid in (manager.remember(OPEN) or {}).items()
                   if mid not in resolved}
        if not mapping:
            return
        locations = manager.remember(LOCATIONS) or {}
        groups = defaultdict(list)
        for mid, tid in mapping.items():
            groups[tid].append(mid)
        titles = {x["channel"]: x["prompt"] for x in choices() if "channel" in x}
        queue = await get_queue(guild)
        ready = set(manager.remember(CARD_UI) or [])
        if ready - mapping.keys():
            ready.intersection_update(mapping)
            manager.remember(CARD_UI, sorted(ready))
        for tid, mids in groups.items():
            try:
                if len(mids) == 1 and locations.get(mids[0]) == QUEUE_ID:
                    if mids[0] not in ready:
                        try:
                            card = await queue.fetch_message(mids[0])
                        except discord.NotFound:
                            forget_notices(mids)
                        else:
                            if bot_message(guild, card):
                                await refresh_card(card)
                    continue
                cards = []
                for mid in mids:
                    card = await find_notice(guild, mid, first=QUEUE_ID)
                    if card is None:
                        forget_notices([mid])
                    else:
                        cards.append(card)
                if not cards:
                    continue
                ticket = await guild.fetch_channel(tid)
                if owner_id(ticket) is None:
                    continue
                central = [card for card in cards if card.channel.id == QUEUE_ID]
                routed = [card for card in cards if card.channel.id in titles]
                original = min(cards, key=lambda x: x.id)
                existing = max(central, key=lambda x: x.id) if central else None
                if existing and (manager.remember(LOCATIONS) or {}).get(existing.id) == QUEUE_ID:
                    await ensure_controls(existing)
                    published = existing
                else:
                    selected = titles[max(routed, key=lambda x: x.id).channel.id] if routed else UNCATEGORIZED
                    details = None
                    async for message in ticket.history(limit=25, before=original.created_at):
                        if message.author.id == owner_id(ticket) and (message.content.strip() or message.attachments):
                            details = message
                            break
                    published = await write_notice(queue, ticket, selected, details, ff,
                                                   notice=existing, first_id=original.id)
                for card in cards:
                    if card.id != published.id:
                        await delete_notice(card)
            except discord.HTTPException:
                log.warning("Could not consolidate unresolved ticket %s; will retry", tid, exc_info=True)
