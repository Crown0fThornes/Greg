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
        self.state.setdefault(flow.INTAKES, {}).setdefault(ticket, {"menu_id": mid})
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
        self.assertIn("Day 9 reminder for <#432>", sent.args[0])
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

    async def test_recess_pings_only_assignees_and_resolution_stops_followups(self):
        self.seed(432, start=self.start.replace(month=1, day=2))
        self.state[flow.ASSIGNMENTS] = {432: [21, 22]}
        await reminders.remind(self.guild, self.ff, now=self.start.replace(month=1, day=6))
        sent = self.log.send.await_args
        self.assertTrue(sent.args[0].startswith("<@21> <@22> Day 3 reminder for <#432>"))
        self.assertIn("4 days unresolved", sent.args[0])
        allowed = sent.kwargs["allowed_mentions"]
        self.assertEqual([user.id for user in allowed.users], [21, 22])
        self.assertFalse(allowed.roles)
        self.assertFalse(allowed.everyone)
        notice = next(iter(self.state[flow.OPEN]))
        flow.queue_resolution(self.state[flow.OPEN].copy(), 432, NS(id=notice, channel=NS(id=flow.QUEUE_ID)))
        await reminders.remind(self.guild, self.ff, now=self.start.replace(month=1, day=9))
        self.log.send.assert_awaited_once()

    async def test_recess_pings_council_when_unassigned_without_replaying_milestones(self):
        anchor = self.seed(432, start=self.start.replace(month=1, day=2))
        self.state[reminders.PROGRESS] = {432: (anchor, 1)}
        for day, sends in ((5, 0), (7, 0), (9, 1), (10, 1), (11, 2)):
            # On Jan 9 the ticket is 7 days old, so the still-due day-6 reminder fires.
            await reminders.remind(self.guild, self.ff, now=self.start.replace(month=1, day=day))
            self.assertEqual(self.log.send.await_count, sends)
        first = self.log.send.await_args_list[0]
        self.assertIn("7 days unresolved", first.args[0])
        self.assertTrue(first.args[0].startswith(f"<@&{self.role.id}> Day 6 reminder for <#432>"))
        self.assertEqual([r.id for r in first.kwargs["allowed_mentions"].roles], [self.role.id])
        self.assertFalse(first.kwargs["allowed_mentions"].everyone)

    async def test_multiple_tickets_for_same_audience_get_separate_posts(self):
        self.seed(432)
        self.seed(433, serial=1)
        await reminders.remind(self.guild, self.ff, now=self.start + timedelta(days=3, hours=1))
        self.assertEqual(self.log.send.await_count, 2)
        posts = [call.args[0] for call in self.log.send.await_args_list]
        self.assertIn("Day 3 reminder for <#432>", posts[0])
        self.assertNotIn("<#433>", posts[0])
        self.assertIn("Day 3 reminder for <#433>", posts[1])
        self.assertNotIn("<#432>", posts[1])

    async def test_reminder_displays_its_own_age_even_if_new_ticket_is_checked_last(self):
        self.seed(432)
        self.seed(433, start=self.start + timedelta(days=1))
        self.seed(434, start=self.start + timedelta(days=7))
        await reminders.remind(self.guild, self.ff, now=self.start + timedelta(days=7))

        posts = [call.args[0] for call in self.log.send.await_args_list]
        self.assertEqual(len(posts), 2)
        self.assertIn("Day 6 reminder for <#432> (now 7 days unresolved).", posts[0])
        self.assertIn("Day 6 reminder for <#433>.", posts[1])
        self.assertTrue(all("<#434>" not in post for post in posts))

    async def test_legacy_ticket_in_old_channel_waits_for_three_days_unresolved(self):
        ticket = discord.utils.time_snowflake(self.start - timedelta(days=952))
        self.seed(ticket)
        self.state[flow.INTAKES].pop(ticket)
        self.state[reminders.PROGRESS] = {ticket: (ticket, 317)}
        await reminders.remind(self.guild, self.ff, now=self.start + timedelta(days=2))
        self.log.send.assert_not_awaited()
        await reminders.remind(self.guild, self.ff, now=self.start + timedelta(days=3))
        self.log.send.assert_awaited_once()
        self.assertIn(f"Day 3 reminder for <#{ticket}>", self.log.send.await_args.args[0])

    async def test_migrating_a_queue_card_preserves_original_unresolved_clock(self):
        self.seed(432, start=self.start + timedelta(days=5))
        self.state[flow.FIRST_NOTICE] = {432: discord.utils.time_snowflake(self.start)}
        await reminders.remind(self.guild, self.ff, now=self.start + timedelta(days=6))
        self.assertIn("Day 6 reminder for <#432>", self.log.send.await_args.args[0])

    async def test_new_details_on_reused_card_restart_milestones(self):
        anchor = self.seed(432)
        self.state[flow.FIRST_NOTICE] = {432: anchor}
        self.state[reminders.PROGRESS] = {432: (anchor, 4)}
        reopened = self.start + timedelta(days=15)
        self.state[flow.INTAKES][432] = {
            "menu_id": discord.utils.time_snowflake(reopened - timedelta(days=1)),
            "details_id": discord.utils.time_snowflake(reopened),
        }
        await reminders.remind(self.guild, self.ff, now=reopened + timedelta(days=2))
        self.log.send.assert_not_awaited()
        await reminders.remind(self.guild, self.ff, now=reopened + timedelta(days=3))
        self.assertIn("Day 3 reminder for <#432>", self.log.send.await_args.args[0])

    async def test_legacy_duplicates_do_not_ping_twice_and_catchup_only_sends_latest(self):
        self.seed(432)
        self.seed(432, start=self.start + timedelta(days=1))
        await reminders.remind(self.guild, self.ff, now=self.start + timedelta(days=9))
        self.log.send.assert_awaited_once()
        self.assertEqual(self.log.send.await_args.args[0].count("<#432>"), 1)
        self.assertIn("Day 9 reminder for <#432>", self.log.send.await_args.args[0])
        await reminders.remind(self.guild, self.ff, now=self.start + timedelta(days=10))
        self.log.send.assert_awaited_once()

    async def test_do_not_publish_links_in_a_public_log(self):
        self.seed(432)
        self.log.permissions_for = lambda _: NS(view_channel=True, mention_everyone=True)
        with self.assertLogs("ticket_reminders", level="WARNING"):
            await reminders.remind(self.guild, self.ff, now=self.start + timedelta(days=3))
        self.log.send.assert_not_awaited()
