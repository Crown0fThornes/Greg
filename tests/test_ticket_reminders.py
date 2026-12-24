from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

import discord

import ticket_flow as flow
import ticket_manager as manager
import ticket_reminders as reminders


class TicketReminderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.state = {}
        def remember(key, value=Ellipsis):
            if value is not Ellipsis:
                self.state[key] = value
            return self.state.get(key)
        patcher = patch.object(manager, "remember", side_effect=remember)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.role = NS(id=78, mentionable=True)
        self.bot = object()
        self.default = object()
        self.log = NS(send=AsyncMock(), permissions_for=lambda x: NS(view_channel=x is not self.default,
                                                                    mention_everyone=x is self.bot))
        self.members = {uid: NS(id=uid, roles=[self.role]) for uid in (21, 22, 23)}
        self.ff = NS(guild=10500, mission_control_channel=4321, leaders_role=self.role.id)
        self.guild = NS(id=self.ff.guild, default_role=self.default, me=self.bot,
                        fetch_channel=AsyncMock(return_value=self.log),
                        get_channel=lambda cid: NS(id=cid), get_role=lambda rid: self.role,
                        get_member=lambda uid: self.members.get(uid), fetch_member=AsyncMock())
        self.start = datetime(2027, 2, 1, 17, tzinfo=timezone.utc)

    def seed(self, ticket, *, start=None, serial=0):
        mid = discord.utils.time_snowflake(start or self.start) + serial
        self.state.setdefault(flow.OPEN, {})[mid] = ticket
        self.state.setdefault(flow.FIRST_NOTICE, {})[ticket] = mid
        return mid

    async def test_reminds_once_each_three_days_with_council_role_and_both_links(self):
        self.seed(432)
        for day, expected in ((2, 0), (3, 1), (3, 1), (5, 1), (6, 2), (8, 2), (9, 3)):
            await reminders.remind(self.guild, self.ff, now=self.start + timedelta(days=day))
            self.assertEqual(self.log.send.await_count, expected)
        self.guild.fetch_channel.assert_awaited_with(self.ff.mission_control_channel)
        sent = self.log.send.await_args
        self.assertEqual([r.id for r in sent.kwargs["allowed_mentions"].roles], [self.role.id])
        self.assertFalse(sent.kwargs["allowed_mentions"].users)
        self.assertFalse(sent.kwargs["allowed_mentions"].everyone)
        self.assertIn("<#432>: 9 days unresolved", sent.args[0])
        self.assertIn(f"<#{flow.QUEUE_ID}>", sent.args[0])

    async def test_assignment_targets_only_the_assignees_for_each_ticket(self):
        self.seed(432)
        self.seed(433, serial=1)
        self.seed(434, serial=2)
        self.state[flow.ASSIGNMENTS] = {432: [21, 22], 433: [23]}
        await reminders.remind(self.guild, self.ff, now=self.start + timedelta(days=3))
        sent = self.log.send.await_args_list
        self.assertEqual(len(sent), 3)
        for call, ids, tid in zip(sent, ([21,22], [23], []), (432,433,434)):
            allowed = call.kwargs["allowed_mentions"]
            self.assertEqual([u.id for u in (allowed.users or [])], ids)
            self.assertEqual([r.id for r in (allowed.roles or [])], [] if ids else [self.role.id])
            self.assertIn(f"<#{tid}>", call.args[0])
            for other in {432,433,434} - {tid}:
                self.assertNotIn(f"<#{other}>", call.args[0])

    async def test_recess_is_silent_and_resolution_stops_followups(self):
        self.seed(432, start=self.start.replace(month=1, day=2))
        self.state[flow.ASSIGNMENTS] = {432: [21, 22]}
        await reminders.remind(self.guild, self.ff, now=self.start.replace(month=1, day=6))
        sent = self.log.send.await_args
        self.assertTrue(sent.args[0].startswith("[Cancelled for recess]"))
        self.assertNotIn("<@", sent.args[0])
        self.assertEqual(sent.kwargs["allowed_mentions"].to_dict(), {"parse": []})
        notice = next(iter(self.state[flow.OPEN]))
        flow.queue_resolution(self.state[flow.OPEN].copy(), 432, NS(id=notice, channel=NS(id=flow.QUEUE_ID)))
        await reminders.remind(self.guild, self.ff, now=self.start.replace(month=1, day=9))
        self.log.send.assert_awaited_once()

    async def test_legacy_duplicates_do_not_ping_twice_and_catchup_only_sends_latest(self):
        self.seed(432)
        self.seed(432, start=self.start + timedelta(days=1))
        await reminders.remind(self.guild, self.ff, now=self.start + timedelta(days=9))
        self.log.send.assert_awaited_once()
        self.assertEqual(self.log.send.await_args.args[0].count("<#432>"), 1)
        self.assertIn("9 days unresolved", self.log.send.await_args.args[0])
        await reminders.remind(self.guild, self.ff, now=self.start + timedelta(days=10))
        self.log.send.assert_awaited_once()

    async def test_do_not_publish_links_in_a_public_log(self):
        self.seed(432)
        self.log.permissions_for = lambda _: NS(view_channel=True, mention_everyone=True)
        with self.assertLogs("ticket_reminders", level="WARNING"):
            await reminders.remind(self.guild, self.ff, now=self.start + timedelta(days=3))
        self.log.send.assert_not_awaited()
