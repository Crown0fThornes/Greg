from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

from commands import council_calendar_announcements as agenda

UTC = timezone.utc
ET = ZoneInfo("America/New_York")


def event(title="Council Meeting - Voice", *, start="2027-03-14T13:00:00-04:00",
          end="2027-03-14T14:00:00-04:00", status="confirmed", id="event-1"):
    return {"id": id, "status": status, "summary": title, "start": {"dateTime": start},
            "end": {"dateTime": end}, "description": "Private @everyone text"}


class CouncilCalendarTests(unittest.IsolatedAsyncioTestCase):
    def test_recognizes_only_confirmed_timed_council_meetings(self):
        self.assertEqual(agenda.parse_meeting(event()).kind, "voice")
        self.assertEqual(agenda.parse_meeting(event("New Session Council Meeting")).kind, "opening")
        for record in (event(status="cancelled"), event(status="tentative"), event("Board Meeting"),
                       event("(Canceled for recess) Council Meeting - Voice"),
                       event(start="2027-03-14"), event("Council Meeting - Voice @everyone")):
            self.assertIsNone(agenda.parse_meeting(record))

    def test_reminder_dates_follow_eastern_wall_time_through_dst(self):
        m = agenda.parse_meeting(event())
        for label, day, hour in [("3d", 11, 13), ("1d", 13, 13), ("1h", 14, 12)]:
            t = datetime(2027, 3, day, hour, tzinfo=ET).astimezone(UTC)
            self.assertIsNone(agenda.due_slot(m, t - timedelta(seconds=1)))
            self.assertEqual(agenda.due_slot(m, t), label)
            self.assertEqual(agenda.due_slot(m, t + timedelta(minutes=25)), label)
            self.assertIsNone(agenda.due_slot(m, t + timedelta(minutes=31)))
        self.assertIsNone(agenda.due_slot(m, m.start))

    def test_reads_expanded_events_and_handles_pagination_without_reading_private_fields(self):
        reply1 = NS(status_code=200, json=lambda: {"items": [event()], "nextPageToken": "next"})
        reply2 = NS(status_code=200, json=lambda: {"items": [event("Board Meeting")]})
        calls = []
        def get(url, **kw):
            calls.append((url, dict(kw["params"])))
            return [reply1, reply2][len(calls)-1]
        result = agenda.read_events("calendar@example.com", datetime(2027, 3, 13, tzinfo=UTC), session=NS(get=get))
        self.assertEqual(len(result), 1)
        self.assertTrue(calls[0][0].endswith("calendar%40example.com/events"))
        self.assertEqual(calls[0][1]["singleEvents"], "true")
        self.assertNotIn("description", calls[0][1]["fields"])
        self.assertEqual(calls[1][1]["pageToken"], "next")
        self.assertTrue(agenda.READ_ONLY.endswith("calendar.events.readonly"))

    async def test_sends_all_three_once_across_restart_and_does_not_ping(self):
        m = agenda.parse_meeting(event("New Session Council Meeting", end="2027-03-14T15:00:00-04:00"))
        channel = NS(send=AsyncMock())
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "sent.sqlite3"
            for t in (datetime(2027, 3, 11, 13, tzinfo=ET),
                      datetime(2027, 3, 13, 13, tzinfo=ET), datetime(2027, 3, 14, 12, tzinfo=ET)):
                now = t.astimezone(UTC)
                await agenda.announce(channel, [m], now, agenda.Sent(path))
                await agenda.announce(channel, [m], now + timedelta(minutes=5), agenda.Sent(path))
        self.assertEqual(channel.send.await_count, 3)
        for call in channel.send.await_args_list:
            self.assertIn("Text starts", call.args[0])
            self.assertIn("voice starts", call.args[0])
            self.assertNotIn("Private", call.args[0])
            self.assertEqual(call.kwargs["allowed_mentions"].to_dict(), {"parse": []})

    async def test_rescheduled_meeting_uses_the_new_start(self):
        moved = agenda.parse_meeting(event(start="2027-03-14T15:00:00-04:00",
                                           end="2027-03-14T16:00:00-04:00"))
        channel = NS(send=AsyncMock())
        with TemporaryDirectory() as tmp:
            journal = agenda.Sent(Path(tmp) / "sent.sqlite3")
            await agenda.announce(channel, [moved], datetime(2027, 3, 14, 12, tzinfo=ET), journal)
            channel.send.assert_not_awaited()
            await agenda.announce(channel, [moved], datetime(2027, 3, 14, 14, tzinfo=ET), journal)
        channel.send.assert_awaited_once()
        self.assertIn(f"<t:{int(moved.start.timestamp())}:F>", channel.send.await_args.args[0])
