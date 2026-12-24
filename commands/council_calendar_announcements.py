"""Read the private Council Calendar and announce only recognized meetings."""

import asyncio
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import sqlite3
from urllib.parse import quote
from zoneinfo import ZoneInfo

import discord

from id_bundle import FF

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
UTC = timezone.utc
DEFAULT_COUNCIL_CHANNEL = "1224828238426275891"
READ_ONLY = "https://www.googleapis.com/auth/calendar.events.readonly"
DATA = Path(__file__).resolve().parents[1] / "data" / "council_calendar_announcements.sqlite3"
GRACE = timedelta(minutes=30)
KINDS = {
    "new session council meeting": "opening",
    "council opening meeting": "opening",
    "opening meeting of the council": "opening",
    "council meeting - text": "text",
    "council meeting - voice": "voice",
}


@dataclass(frozen=True)
class Meeting:
    event_id: str
    start: datetime
    end: datetime
    kind: str


def parse_meeting(event):
    if event.get("status") != "confirmed":
        return None
    kind = KINDS.get(str(event.get("summary", "")).strip().casefold())
    if not kind or not isinstance(event.get("id"), str) or not event["id"]:
        return None
    try:
        start = datetime.fromisoformat(event["start"]["dateTime"])
        end = datetime.fromisoformat(event["end"]["dateTime"])
    except (KeyError, ValueError, TypeError):
        return None
    if start.utcoffset() is None or end.utcoffset() is None or end <= start:
        return None
    return Meeting(event["id"], start.astimezone(UTC), end.astimezone(UTC), kind)


def due_slot(meeting, now):
    if now >= meeting.start:
        return None
    eastern = meeting.start.astimezone(ET)
    deadlines = (
        ("1h", meeting.start - timedelta(hours=1)),
        ("1d", (eastern - timedelta(days=1)).astimezone(UTC)),
        ("3d", (eastern - timedelta(days=3)).astimezone(UTC)),
    )
    for label, when in deadlines:
        if when <= now <= when + GRACE:
            return label
    return None


def text(meeting):
    ts = int(meeting.start.timestamp())
    end = int(meeting.end.timestamp())
    if meeting.kind == "opening":
        title = "Council Opening Meeting"
        voice = int((meeting.start + timedelta(hours=1)).timestamp())
        detail = f"Text starts at <t:{ts}:t>; voice starts at <t:{voice}:t>."
    else:
        title = f"Council Meeting · {meeting.kind.title()}"
        detail = f"Format: {meeting.kind} in Discord."
    return f"**{title}**\n<t:{ts}:F> to <t:{end}:t> (<t:{ts}:R>)\n{detail}"


def read_events(calendar_id, now, *, session=None):
    if session is None:
        from google.auth import default
        from google.auth.transport.requests import AuthorizedSession
        credentials, _ = default(scopes=[READ_ONLY])
        with AuthorizedSession(credentials) as authenticated:
            return read_events(calendar_id, now, session=authenticated)
    path = f"https://www.googleapis.com/calendar/v3/calendars/{quote(calendar_id, safe='')}/events"
    params = {
        "timeMin": now.astimezone(UTC).isoformat(),
        "timeMax": (now + timedelta(days=4)).astimezone(UTC).isoformat(),
        "singleEvents": "true",
        "showDeleted": "false",
        "maxResults": 250,
        "fields": "nextPageToken,items(id,summary,status,start(dateTime),end(dateTime))",
    }
    meetings = []
    seen = set()
    while True:
        result = session.get(path, params=params, timeout=(5, 12), allow_redirects=False)
        if result.status_code != 200:
            # Do not include response bodies or credential details in staff logs.
            raise RuntimeError(f"Calendar API returned HTTP {result.status_code}")
        response = result.json()
        meetings.extend(m for item in response.get("items", ()) if (m := parse_meeting(item)))
        token = response.get("nextPageToken")
        if not token:
            return meetings
        if token in seen:
            raise RuntimeError("Unexpected repeated Calendar pagination token")
        seen.add(token)
        params["pageToken"] = token


class Sent:
    def __init__(self, path=DATA):
        self.path = path

    def claim(self, key, now):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS announcements (key TEXT PRIMARY KEY, recorded INTEGER NOT NULL)")
            timestamp = int(now.timestamp())
            db.execute("DELETE FROM announcements WHERE recorded < ?", (timestamp - 30 * 86400,))
            return bool(db.execute("INSERT OR IGNORE INTO announcements VALUES (?, ?)", (key, timestamp)).rowcount)

    def unclaim(self, key):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM announcements WHERE key = ?", (key,))


async def announce(channel, meetings, now, sent):
    for meeting in sorted(meetings, key=lambda item: item.start):
        slot = due_slot(meeting, now)
        if slot is None:
            continue
        key = f"{meeting.event_id}:{int(meeting.start.timestamp())}:{slot}"
        if not sent.claim(key, now):
            continue
        try:
            await channel.send(text(meeting), allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.NotFound):
            sent.unclaim(key)
            raise
        # If Discord's delivery is uncertain, keep the claim so we do not repeat it.


async def run(client):
    calendar = os.getenv("GREG_COUNCIL_CALENDAR_ID", "").strip()
    target = os.getenv("GREG_COUNCIL_ANNOUNCEMENTS_CHANNEL_ID", DEFAULT_COUNCIL_CHANNEL).strip()
    if not calendar or not target.isascii() or not target.isdecimal() or len(target) > 20:
        return
    guild = client.get_guild(FF.guild)
    if guild is None:
        return
    try:
        channel = await guild.fetch_channel(int(target))
        role = guild.get_role(FF.leaders_role)
        if (not isinstance(channel, discord.TextChannel)
                or channel.permissions_for(guild.default_role).view_channel
                or role is None or not channel.permissions_for(role).view_channel):
            log.warning("Meeting announcements need a private channel visible to Council.")
            return
        now = datetime.now(UTC)
        meetings = await asyncio.to_thread(read_events, calendar, now)
        await announce(channel, meetings, datetime.now(UTC), Sent())
    except Exception as exc:
        log.warning("Council calendar check failed: %s%s", type(exc).__name__,
                    f" ({exc})" if type(exc) is RuntimeError else "")
