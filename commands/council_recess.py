"""Recess policy for routine Friendly Farmers Council and committee posts."""

from datetime import datetime, timedelta, timezone
import re

import discord


# Greg's "server time" stays on UTC-4 year-round.
SERVER_TIME = timezone(timedelta(hours=-4))
PREFIX = "[Cancelled for recess]"
PAREN_USER = re.compile(r"[ \t]*\(<@!?\d+>\)")
PING = re.compile(r"<@(?:[!&])?\d+>|(?<!\w)@(?:everyone|here)\b")


def in_recess(now=None):
    now = now if now is not None else datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Recess checks require a timezone-aware datetime.")
    day = now.astimezone(SERVER_TIME).date()
    return (day.month == 12 and day.day >= 21
            or day.month in (1, 4, 7, 10) and day.day <= 14)


def cancelled(content, *, guild=None):
    """Strip notification markup; optionally keep readable names for staff reports."""
    def replace(match):
        token = match[0]
        if guild is not None and token.startswith("<@") and not token.startswith("<@&"):
            member = guild.get_member(int(token[2:-1].lstrip("!")))
            if member is not None:
                name = member.display_name.replace("\n", " ").replace("\r", " ")
                return discord.utils.escape_mentions(discord.utils.escape_markdown(name))
            return "member " + token[2:-1].lstrip("!")
        return ""

    lines = []
    for line in content.splitlines():
        cleaned = line if guild is not None else PAREN_USER.sub("", line)
        cleaned = PING.sub(replace, cleaned)
        if cleaned != line:
            if not cleaned.strip():
                continue
            cleaned = re.sub(r"(?<=\S) {2,}(?=\S)", " ", cleaned)
            cleaned = re.sub(r"[ \t]+([,.;!?])", r"\1", cleaned).strip()
        lines.append(cleaned)
    body = "\n".join(lines).strip()
    if body.startswith(PREFIX):
        return body
    return f"{PREFIX}\n{body}" if body else PREFIX


async def send_routine(channel, content, *, now=None, display_users=None, **kwargs):
    """Send from an explicitly routine staff-notification path, not a global filter."""
    if in_recess(now):
        content = cancelled(content, guild=display_users)
        kwargs["allowed_mentions"] = discord.AllowedMentions.none()
    return await channel.send(content, **kwargs)
