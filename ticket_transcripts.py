"""Private support transcript publishing and metadata-only Rolodex links."""

import asyncio
from datetime import datetime, timedelta, timezone
from io import BytesIO
import logging
import os
from pathlib import Path
import re
import stat

import discord

from id_bundle import FF
import ticket_manager as manager

DESTINATION_ID = 1468436748949524633
LEGACY_ID = 1033544493728809000
PUBLISHED = "ticket_transcripts_published_v1"
HISTORY = "ticket_transcript_history_v1"
LEGACY_CLEANUP_MONTH = "ticket_transcript_local_cleanup_month_v1"
LEGACY_FILE = re.compile(r"transcript_of_[^/\\]+\.txt")
MAX_LEGACY_FILE_SIZE = 25 * 1024 * 1024
LEGACY_SUMMARY = re.compile(r"An old Greg support ticket, (.+) has been transcribed and deleted \(6 months\+ no activity\)\.")
LEGACY_OWNER = re.compile(r"ID: ([0-9]{17,20})")
NEW_HEADER = re.compile(r"Ticket transcript for <@([0-9]{17,20})>\nID: \1\nUsername: [^\n]+\nTicket channel ID: ([0-9]{17,20})")
log = logging.getLogger(__name__)
_publish_lock = asyncio.Lock()
_history_lock = asyncio.Lock()
_cleanup_lock = asyncio.Lock()


class UnsafeTranscriptDestination(ValueError):
    pass


def can_read(channel, member):
    permissions = channel.permissions_for(member)
    return permissions.view_channel and permissions.read_message_history


async def complete_roster(guild):
    if not guild.chunked:
        await guild.chunk(cache=True)
    return guild.chunked


def private(guild, channel):
    return (isinstance(channel, discord.TextChannel) and channel.guild.id == guild.id
            and not channel.permissions_for(guild.default_role).view_channel)


def shares_safely(guild, destination, source):
    # With a complete roster check the effective permissions of everyone who
    # can see the receiving channel, including channel-specific overwrites.
    return guild.chunked and private(guild, destination) and all(
        member.id == guild.me.id or can_read(source, member)
        for member in destination.members
    )


async def channel_for(guild, channel_id):
    return guild.get_channel(channel_id) or await guild.fetch_channel(channel_id)


def message_link(guild_id, channel_id, message_id):
    return f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}"


def safe_username(name):
    one_line = " ".join(name.split())[:100]
    return discord.utils.escape_mentions(discord.utils.escape_markdown(one_line)) or "Unknown"


async def publish(guild, origin_id, *, client=None):
    """Post first, then let the existing caller delete only after success."""
    if guild.id != FF.guild:
        raise UnsafeTranscriptDestination("Transcript publication is limited to Friendly Farmers.")
    async with _publish_lock:
        origin = await guild.fetch_channel(origin_id)
        target = await guild.fetch_channel(DESTINATION_ID)
        old_target = await guild.fetch_channel(LEGACY_ID)
        if not await complete_roster(guild) or not shares_safely(guild, target, old_target):
            raise UnsafeTranscriptDestination("The transcript channel is not private or widens the existing audience.")
        topic = origin.topic or ""
        if not re.fullmatch(r"[0-9]{17,20}", topic):
            raise UnsafeTranscriptDestination("A ticket must have a valid owner ID before transcription.")
        owner_id = int(topic)
        sent = manager.remember(PUBLISHED) or {}
        if origin_id in sent:
            try:
                return await target.fetch_message(sent[origin_id])
            except discord.NotFound:
                pass
        member = guild.get_member(owner_id)
        name = member.name if member is not None else None
        lines = []
        async for message in origin.history(limit=None, oldest_first=True):
            if member is None and message.author.id == owner_id:
                name = message.author.name
            lines.append(f"{message.created_at} - {message.author.display_name}: {message.clean_content}")
        if name is None and client is not None:
            try:
                name = (await client.fetch_user(owner_id)).name
            except discord.NotFound:
                pass
        # Check again after reading a potentially long ticket.
        target = await guild.fetch_channel(DESTINATION_ID)
        old_target = await guild.fetch_channel(LEGACY_ID)
        if not shares_safely(guild, target, old_target):
            raise UnsafeTranscriptDestination("The transcript audience changed while preparing the file.")
        content = (f"Ticket transcript for <@{owner_id}>\nID: {owner_id}\n"
                   f"Username: {safe_username(name or 'Unknown')}\nTicket channel ID: {origin_id}")
        with BytesIO("\n".join(lines).encode("utf-8")) as data:
            attachment = discord.File(data, filename=f"ticket-transcript-{origin_id}.txt")
            try:
                message = await target.send(content, file=attachment, allowed_mentions=discord.AllowedMentions.none())
            finally:
                attachment.close()
        sent[origin_id] = message.id
        manager.remember(PUBLISHED, sent)
        return message


def _file_identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


async def cleanup_legacy_files(guild, *, directory=None, now=None):
    """Remove only old local copies verified against Greg's private archive."""
    if guild.id != FF.guild:
        return 0
    now = now or datetime.now(timezone.utc)
    month = (now.year, now.month)
    cutoff = (now - timedelta(days=30)).timestamp()
    directory = Path.cwd() if directory is None else Path(directory)
    async with _cleanup_lock:
        if manager.remember(LEGACY_CLEANUP_MONTH) == month:
            return 0
        pending = {}
        for path in directory.glob("transcript_of_*.txt"):
            if not LEGACY_FILE.fullmatch(path.name):
                continue
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if (stat.S_ISREG(info.st_mode) and info.st_mtime <= cutoff
                    and info.st_size <= MAX_LEGACY_FILE_SIZE):
                pending[path.name] = (path, info)
        removed = 0
        if pending:
            archive = await guild.fetch_channel(LEGACY_ID)
            if not private(guild, archive):
                return 0
            async for message in archive.history(limit=None):
                if message.author.id != guild.me.id:
                    continue
                for attachment in message.attachments:
                    candidate = pending.get(attachment.filename)
                    if candidate is None:
                        continue
                    path, info = candidate
                    if attachment.size != info.st_size:
                        continue
                    try:
                        uploaded = await attachment.read()
                    except discord.NotFound:
                        continue
                    try:
                        expected = _file_identity(info)
                        if _file_identity(path.lstat()) != expected:
                            continue
                        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                                     | getattr(os, "O_NONBLOCK", 0))
                        with os.fdopen(fd, "rb") as local:
                            if (_file_identity(os.fstat(local.fileno())) != expected
                                    or local.read(info.st_size + 1) != uploaded):
                                continue
                        # Do not remove a file replaced while we checked its upload.
                        if _file_identity(path.lstat()) != expected:
                            continue
                        path.unlink()
                    except FileNotFoundError:
                        pending.pop(attachment.filename)
                        continue
                    pending.pop(attachment.filename)
                    removed += 1
                if not pending:
                    break
        manager.remember(LEGACY_CLEANUP_MONTH, month)
        if removed:
            log.info("Removed %d verified legacy transcript copies", removed)
        return removed


async def _index(guild, channel):
    """Read message headers and attachment names only; keep original files where they are."""
    async with _history_lock:
        key = f"{HISTORY}:{guild.id}:{channel.id}"
        last, records = manager.remember(key) or (0, {})
        files = {}
        pending = None
        opts = {"limit": None, "oldest_first": True}
        if last:
            opts["after"] = discord.Object(id=last)
        async for message in channel.history(**opts):
            last = message.id
            if message.author.id != guild.me.id:
                continue
            content = message.content.strip()
            names = {attachment.filename for attachment in message.attachments}
            if channel.id == DESTINATION_ID:
                match = NEW_HEADER.fullmatch(content)
                if match and f"ticket-transcript-{match[2]}.txt" in names:
                    records[message.id] = int(match[1])
                continue
            owner = LEGACY_OWNER.fullmatch(content)
            if owner and pending is not None:
                records[pending] = int(owner[1])
            pending = None
            summary = LEGACY_SUMMARY.fullmatch(content)
            if summary:
                pending = files.pop(f"transcript_of_{summary[1]}.txt", None)
            for filename in names:
                if filename.startswith("transcript_of_") and filename.endswith(".txt"):
                    files[filename] = message.id
                    if len(files) > 20:
                        files.pop(next(iter(files)))
        manager.remember(key, (last, records))
        return records


async def profile_links(context, accounts):
    guild, output = context.guild, context.channel
    actor = getattr(context, "author", None)
    if actor is None or not private(guild, output):
        return []
    try:
        if not await complete_roster(guild):
            return []
    except discord.HTTPException:
        log.warning("Could not verify the Rolodex audience")
        return []
    topics = {str(uid) for uid in accounts}
    links = []
    for kind in ("open", "closed"):
        try:
            _, candidates = await manager.category_snapshot(guild, kind, fresh=False)
        except discord.HTTPException:
            log.warning("Could not check %s tickets for Rolodex", kind)
            continue
        for ticket in sorted(candidates, key=lambda channel: channel.id, reverse=True):
            if not isinstance(ticket, discord.TextChannel) or ticket.topic not in topics:
                continue
            if can_read(ticket, actor) and shares_safely(guild, output, ticket):
                status = "Archived ticket" if kind == "closed" else "Open ticket"
                links.append(f"[{status}](https://discord.com/channels/{guild.id}/{ticket.id})")
    transcripts = []
    for cid in (DESTINATION_ID, LEGACY_ID):
        try:
            source = await channel_for(guild, cid)
            if not private(guild, source) or not can_read(source, actor) or not shares_safely(guild, output, source):
                continue
            records = await _index(guild, source)
            for mid, owner_id in records.items():
                if owner_id in accounts:
                    transcripts.append((mid, cid))
        except discord.HTTPException:
            log.warning("Could not check transcript posts in channel %s for Rolodex", cid)
    for mid, cid in sorted(transcripts, reverse=True):
        day = discord.utils.snowflake_time(mid).date().isoformat()
        links.append(f"[Transcript · {day}]({message_link(guild.id, cid, mid)})")
    return ["**Support tickets:**", *links, ""] if links else []
