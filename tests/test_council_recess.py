import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import discord

from commands import council_recess as recess


class RecessDates(unittest.TestCase):
    def test_all_recess_windows_start_and_end_at_server_midnight(self):
        for start, end in (
            (datetime(2026, 12, 21), datetime(2027, 1, 15)),
            (datetime(2027, 4, 1), datetime(2027, 4, 15)),
            (datetime(2027, 7, 1), datetime(2027, 7, 15)),
            (datetime(2027, 10, 1), datetime(2027, 10, 15)),
        ):
            with self.subTest(start=start):
                start = start.replace(tzinfo=recess.SERVER_TIME).astimezone(timezone.utc)
                end = end.replace(tzinfo=recess.SERVER_TIME).astimezone(timezone.utc)
                self.assertEqual((start.hour, end.hour), (4, 4))
                self.assertFalse(recess.in_recess(start - timedelta(seconds=1)))
                self.assertTrue(recess.in_recess(start))
                self.assertTrue(recess.in_recess(end - timedelta(seconds=1)))
                self.assertFalse(recess.in_recess(end))

    def test_preserves_body_and_channel_links_and_removes_notification_tokens(self):
        original = "<@&123> @everyone\nReview the task. <@!456> <@789>\nDetails in <#42> @here"
        self.assertEqual(recess.cancelled(original),
                         "[Cancelled for recess]\nReview the task.\nDetails in <#42>")
        report = recess.cancelled(
            "Report: <@456>", guild=SimpleNamespace(
                get_member=lambda _: SimpleNamespace(display_name="Player @everyone")))
        self.assertIn("Player", report)
        self.assertNotIn("@everyone", report)
        self.assertEqual(report, recess.cancelled(report))


def load_jobs(*names):
    """Run real scheduled coroutine bodies without booting the Discord client."""
    source = Path(__file__).resolve().parents[1] / "commands" / "commands.py"
    tree = ast.parse(source.read_text())
    jobs = [node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name in names]
    for job in jobs:
        job.decorator_list = []
    env = {"FF": SimpleNamespace(guild=647883751853916162)}
    exec(compile(ast.Module(body=jobs, type_ignores=[]), str(source), "exec"), env)
    return env


class Dispatch(unittest.IsolatedAsyncioTestCase):
    async def test_same_job_quiet_during_recess_then_normal(self):
        jobs = load_jobs("newspaper_reminders")
        channel = SimpleNamespace(send=AsyncMock())
        guild = SimpleNamespace(fetch_channel=AsyncMock(return_value=channel))
        friday = datetime(2027, 1, 8, 12, tzinfo=recess.SERVER_TIME)
        for is_recess in (True, False):
            instant = friday if is_recess else friday + timedelta(days=7)
            with patch.object(recess, "datetime", SimpleNamespace(now=lambda _: instant)):
                await jobs["newspaper_reminders"](None, guild, instant)
            sent = channel.send.await_args
            self.assertEqual(sent.args[0].startswith(recess.PREFIX), is_recess)
            self.assertEqual("<@&1111173789179453451>" in sent.args[0], not is_recess)
            if is_recess:
                self.assertEqual(sent.kwargs["allowed_mentions"].to_dict(), {"parse": []})
            else:
                self.assertNotIn("allowed_mentions", sent.kwargs)

    async def test_required_election_unchanged(self):
        jobs = load_jobs("election_reminder1")
        channel = SimpleNamespace(send=AsyncMock())
        guild = SimpleNamespace(fetch_channel=AsyncMock(return_value=channel))
        client = SimpleNamespace(get_guild=lambda _: guild)
        with patch.object(recess, "in_recess", return_value=True):
            await jobs["election_reminder1"](client)
        channel.send.assert_awaited_once_with("Elections must start today! <@&1198350179141693500>")

    async def test_allowed_mentions_and_send_options(self):
        channel = SimpleNamespace(send=AsyncMock())
        normal = discord.AllowedMentions(roles=True)
        content = "<@&123>\nPlease check the log."
        now = datetime(2027, 1, 5, 12, tzinfo=timezone.utc)
        await recess.send_routine(channel, content, now=now, allowed_mentions=normal, nonce=7)
        channel.send.assert_awaited_once_with(
            "[Cancelled for recess]\nPlease check the log.", nonce=7,
            allowed_mentions=channel.send.await_args.kwargs["allowed_mentions"])
        self.assertEqual(channel.send.await_args.kwargs["allowed_mentions"].to_dict(), {"parse": []})
        await recess.send_routine(channel, content, now=now + timedelta(days=14), allowed_mentions=normal)
        channel.send.assert_awaited_with(content, allowed_mentions=normal)
