from datetime import datetime, timezone
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

import discord

import ticket_flow as flow
import ticket_manager as manager


class TicketFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.state = {}
        def remember(key, value=Ellipsis):
            if value is not Ellipsis:
                self.state[key] = value
            return self.state.get(key)
        store = patch.object(manager, "remember", side_effect=remember)
        store.start()
        self.addCleanup(store.stop)
        self.ff = NS(guild=10400, leaders_role=42, mission_control_channel=121)
        self.owner = NS(id=3, bot=False, roles=[])
        self.council = NS(id=8, bot=False, roles=[NS(id=42)])
        self.outsider = NS(id=10, bot=False, roles=[])
        self.bot = NS(id=99, bot=True, roles=[])
        self.ticket = NS(id=11, topic="3", send=AsyncMock(), fetch_message=AsyncMock(),
                         permissions_for=lambda m: NS(view_channel=m == self.owner),
                         edit=AsyncMock(), delete=AsyncMock())
        self.queue = NS(id=flow.QUEUE_ID, send=AsyncMock(), members=[self.council],
                        fetch_message=AsyncMock(),
                        permissions_for=lambda role: NS(view_channel=False))
        self.guild = NS(id=self.ff.guild, me=self.bot, default_role=object(),
                        fetch_channel=AsyncMock(side_effect=lambda cid: self.queue if cid == flow.QUEUE_ID else self.ticket),
                        get_member=Mock(return_value=self.owner))
        self.ticket.guild = self.guild
        self.menu = self.msg(12, self.ticket, self.bot)
        self.ticket.send.return_value = self.menu
        self.details = self.msg(13, self.ticket, self.owner, "My prize? @everyone <@123456789012345678>")
        self.ticket.fetch_message.return_value = self.details
        self.card = self.msg(14, self.queue, self.bot)
        self.queue.send.return_value = self.card
        self.queue.fetch_message.return_value = self.card

    def msg(self, mid, channel, author, text=""):
        message = NS(id=mid, author=author, channel=channel, content=text, attachments=[],
                     reactions=[], created_at=datetime.now(timezone.utc), jump_url=f"https://discord.com/channels/10400/{channel.id}/{mid}",
                     add_reaction=AsyncMock(), edit=AsyncMock(), delete=AsyncMock(),
                     remove_reaction=AsyncMock(), clear_reactions=AsyncMock())
        return message

    def ctx(self, message, *, member=None, emoji=None):
        return NS(guild=self.guild, channel=message.channel, message=message, author=message.author,
                  user=member, emoji=emoji)

    async def test_opens_with_sorting_and_quotes_first_details_in_one_queue(self):
        await flow.welcome(self.ticket, self.owner)
        args, kwargs = self.ticket.send.await_args
        self.assertTrue(args[0].startswith("<@3>"))
        self.assertIn("Do any of the following apply?", args[0])
        self.assertNotIn("Please drop a message", args[0])
        self.assertEqual([u.id for u in kwargs["allowed_mentions"].users], [3])
        self.assertEqual(self.menu.add_reaction.await_count, len(flow.choices()))
        for actor in (self.outsider, self.owner, self.owner):
            await flow.react_to_intake(self.ctx(self.menu, member=actor, emoji="🎁"), self.ff)
        self.assertEqual(self.ticket.send.await_count, 1)
        self.menu.edit.assert_awaited_once()
        self.assertEqual(self.menu.edit.await_args.kwargs["content"],
                         "Got it, you’re interested in Farmmas Prize collection! Please drop a message letting us know how we can help.")
        self.menu.clear_reactions.assert_awaited_once_with()
        self.queue.send.assert_not_awaited()
        self.details.created_at = datetime(2027, 1, 15, 4, tzinfo=timezone.utc)
        await flow.on_details(self.ctx(self.details), self.ff)
        await flow.on_details(self.ctx(self.details), self.ff)
        self.assertEqual(self.ticket.send.await_count, 2)
        self.assertEqual(self.ticket.send.await_args.args[0],
                         "Thank you! Please be patient as we wait for an available Council Member.")
        self.assertEqual(self.ticket.send.await_args.kwargs["allowed_mentions"].to_dict(), {"parse": []})
        self.queue.send.assert_awaited_once()
        sent = self.queue.send.await_args
        self.assertTrue(sent.args[0].startswith("# 🎁 Farmmas Prize collection\n> “My prize?"))
        self.assertNotIn("@everyone", sent.args[0])
        self.assertEqual(sent.kwargs["allowed_mentions"].to_dict(), {"parse": []})
        self.assertEqual(self.state[flow.OPEN], {14: 11})
        self.assertNotIn("Assigned:", sent.args[0])
        self.assertNotIn(flow.ASSIGN_HELP, sent.args[0])
        self.assertEqual(sent.args[0].splitlines()[-1],
                         "React with ✅ to resolve; 🔄 to force reopen; 🙋 to assign this ticket to me")
        self.assertIn(unittest.mock.call("🔄"), self.card.add_reaction.await_args_list)

    async def test_recess_acknowledgment_ignores_staff_and_sends_for_first_owner_attachment(self):
        await flow.welcome(self.ticket, self.owner)
        await flow.react_to_intake(self.ctx(self.menu, member=self.owner, emoji="❔"), self.ff)
        staff = self.msg(15, self.ticket, self.council, "Staff message")
        await flow.on_details(self.ctx(staff), self.ff)
        self.assertEqual(self.ticket.send.await_count, 1)
        self.details.created_at = datetime(2027, 1, 15, 3, 59, tzinfo=timezone.utc)
        self.details.content = ""
        self.details.attachments = [object()]
        await flow.on_details(self.ctx(self.details), self.ff)
        self.assertEqual(self.ticket.send.await_count, 2)
        self.assertEqual(self.ticket.send.await_args.args[0],
                         "Thank you! The Council is currently on “recess”, "
                         "please be extra patient as you wait for a reply during this time.")
        self.assertEqual(self.ticket.send.await_args.kwargs["allowed_mentions"].to_dict(), {"parse": []})

    async def test_menu_cleanup_failure_keeps_selection_and_updates_existing_card(self):
        await flow.welcome(self.ticket, self.owner)
        await flow.on_details(self.ctx(self.details), self.ff)
        self.menu.clear_reactions.side_effect = discord.Forbidden(
            NS(status=403, reason="Forbidden"), "Missing Permissions")
        with self.assertLogs(flow.log, "WARNING"):
            await flow.react_to_intake(self.ctx(self.menu, member=self.owner, emoji="❔"), self.ff)
        self.assertEqual(self.state[flow.INTAKES][self.ticket.id]["selected"], "Other")
        self.assertEqual(self.menu.edit.await_args.kwargs["content"],
                         "Got it, you’re interested in Other! Please drop a message letting us know how we can help.")
        self.card.edit.assert_awaited_once()
        self.assertTrue(self.card.edit.await_args.kwargs["content"].startswith("# ❔ Other"))

    async def test_menu_edit_failure_sends_one_fallback_prompt(self):
        await flow.welcome(self.ticket, self.owner)
        self.menu.edit.side_effect = discord.NotFound(
            NS(status=404, reason="Not Found"), "Unknown Message")
        self.menu.clear_reactions.side_effect = self.menu.edit.side_effect
        with self.assertLogs(flow.log, "WARNING"):
            for _ in range(2):
                await flow.react_to_intake(self.ctx(self.menu, member=self.owner, emoji="🎁"), self.ff)
        self.assertEqual(self.ticket.send.await_count, 2)
        self.assertTrue(self.ticket.send.await_args.args[0].startswith("<@3> Got it,"))
        self.assertEqual(self.state[flow.INTAKES][self.ticket.id]["selected"], "Farmmas Prize collection")

    async def test_queue_retry_does_not_repeat_acknowledgment(self):
        await flow.welcome(self.ticket, self.owner)
        self.queue.send.side_effect = [RuntimeError("Queue temporarily unavailable"), self.card]
        with self.assertRaisesRegex(RuntimeError, "temporarily unavailable"):
            await flow.on_details(self.ctx(self.details), self.ff)
        await flow.on_details(self.ctx(self.details), self.ff)
        self.assertEqual(self.ticket.send.await_count, 2)
        self.assertEqual(self.queue.send.await_count, 2)

    async def test_message_before_reaction_updates_same_notice(self):
        await flow.welcome(self.ticket, self.owner)
        await flow.on_details(self.ctx(self.details), self.ff)
        self.assertTrue(self.queue.send.await_args.args[0].startswith("# ❔ Uncategorized"))
        await flow.react_to_intake(self.ctx(self.menu, member=self.owner, emoji="❔"), self.ff)
        self.queue.send.assert_awaited_once()
        self.assertTrue(self.card.edit.await_args.kwargs["content"].startswith("# ❔ Other\n> “My prize?"))

    async def test_quote_does_not_escape_to_unapproved_viewers(self):
        self.queue.members.append(self.outsider)
        await flow.welcome(self.ticket, self.owner)
        await flow.on_details(self.ctx(self.details), self.ff)
        posted = self.queue.send.await_args.args[0]
        self.assertIn("Message visible in the ticket only", posted)
        self.assertNotIn("My prize?", posted)

    async def test_several_council_members_can_assign_and_unassign(self):
        flow.remember_notice(self.card, self.ticket.id)
        second = NS(id=18, bot=False, roles=[NS(id=42)])
        for actor in (self.outsider, self.council, self.council, second):
            await flow.react_to_queue(self.ctx(self.card, member=actor, emoji="🙋"), self.ff)
        self.assertEqual(flow.assignees(self.ticket.id), [8, 18])
        self.card.edit.assert_not_awaited()
        client = NS(get_guild=lambda _: self.guild)
        payload = NS(guild_id=self.guild.id, channel_id=self.queue.id, message_id=self.card.id,
                     user_id=self.council.id, emoji="🙋")
        await flow.on_assignment_removed(client, payload, self.ff)
        self.assertEqual(flow.assignees(self.ticket.id), [18])
        self.card.edit.assert_not_awaited()
        self.queue.send.assert_not_awaited()

    async def test_maintenance_cleans_existing_card_once_and_keeps_assignment_reaction(self):
        flow.remember_notice(self.card, self.ticket.id)
        self.state[flow.ASSIGNMENTS] = {self.ticket.id: [8]}
        self.card.content = ("# Farmmas Prize collection\n> “A ticket”\n\n"
                             "React with ✅ to resolve (keeps the ticket open); 🔄 to force reopen.\n\n"
                             "**Assigned:** <@8>\n" + flow.ASSIGN_HELP)
        await flow.migrate_queue(self.guild, self.ff)
        await flow.migrate_queue(self.guild, self.ff)
        self.card.edit.assert_awaited_once()
        self.queue.fetch_message.assert_awaited_once_with(self.card.id)
        self.card.add_reaction.assert_any_await("🙋")
        self.assertEqual(self.card.edit.await_args.kwargs["content"],
                         "# 🎁 Farmmas Prize collection\n> “A ticket”\n\n" + flow.CARD_ACTIONS)
        self.assertEqual(flow.assignees(self.ticket.id), [8])


    async def test_staff_resolve_only_removes_queue_card(self):
        flow.remember_notice(self.card, self.ticket.id)
        await flow.react_to_queue(self.ctx(self.card, member=self.outsider, emoji="✅"), self.ff)
        self.card.delete.assert_not_awaited()
        with patch.object(manager, "_open_ticket", new=AsyncMock()) as opening:
            await flow.react_to_queue(self.ctx(self.card, member=self.council, emoji="✅"), self.ff)
            await flow.react_to_queue(self.ctx(self.card, member=self.council, emoji="✅"), self.ff)
        opening.assert_not_awaited()
        self.card.delete.assert_awaited_once()
        self.ticket.edit.assert_not_awaited()
        self.ticket.delete.assert_not_awaited()
        self.assertFalse(self.state[flow.OPEN])

    async def test_stale_duplicate_does_not_block_deleting_clicked_notice(self):
        flow.remember_notice(self.card, self.ticket.id)
        legacy = NS(id=1546995419639185408)
        old = self.msg(15, legacy, self.bot)
        flow.remember_notice(old, self.ticket.id)
        response = NS(status=403, reason="Forbidden")
        error = discord.Forbidden(response, "Missing permissions")
        ctx = self.ctx(self.card, member=self.council, emoji="✅")
        with patch.object(flow, "find_notice", new=AsyncMock(side_effect=error)):
            with self.assertLogs("ticket_flow", level="WARNING"):
                await flow.react_to_queue(ctx, self.ff)
        self.card.delete.assert_awaited_once()
        self.ticket.delete.assert_not_awaited()
        self.assertFalse(self.state[flow.OPEN])
        self.assertEqual(self.state[flow.RESOLVED], {15: legacy.id})
        with patch.object(flow, "find_notice", new=AsyncMock(return_value=old)):
            await flow.migrate_queue(self.guild, self.ff)
        old.delete.assert_awaited_once()
        self.assertFalse(self.state[flow.RESOLVED])
        self.queue.send.assert_not_awaited()

    async def test_resolve_retries_transient_discord_delete_failure(self):
        flow.remember_notice(self.card, self.ticket.id)
        response = NS(status=503, reason="Unavailable")
        self.card.delete.side_effect = [discord.HTTPException(response, "Retry later"), None]
        ctx = self.ctx(self.card, member=self.council, emoji="✅")
        with self.assertLogs("ticket_flow", level="WARNING"):
            await flow.react_to_queue(ctx, self.ff)
        self.assertIn(self.card.id, self.state[flow.RESOLVED])
        await flow.react_to_queue(ctx, self.ff)
        self.assertEqual(self.card.delete.await_count, 2)
        self.assertFalse(self.state[flow.RESOLVED])
        self.ticket.delete.assert_not_awaited()

    async def test_force_reopen_uses_owner_but_removes_the_reactors_reaction(self):
        flow.remember_notice(self.card, self.ticket.id)
        with patch.object(manager, "_open_ticket", new=AsyncMock()) as opening:
            await flow.react_to_queue(self.ctx(self.card, member=self.council, emoji="🔄"), self.ff)
        opening.assert_awaited_once_with(None, self.owner, self.guild, self.ff,
                                         notify_existing=False, start_intake=False)
        self.card.remove_reaction.assert_awaited_once_with("🔄", self.council)
        self.assertEqual(self.state[flow.OPEN], {14: 11})

    async def test_force_restore_refreshes_inactivity_without_new_intake(self):
        self.ticket.set_permissions = AsyncMock()
        self.ticket.overwrites_for = Mock(return_value=discord.PermissionOverwrite(view_channel=False))
        mission = NS(send=AsyncMock())
        destination = NS(id=manager.BASE_OPEN)
        rank_one = NS(id=7)
        await manager.restore_ticket(self.ticket, self.owner, "ticket", destination, self.guild,
                                     rank_one, mission, start_intake=False)
        self.ticket.edit.assert_awaited_once_with(name="ticket", category=destination)
        self.ticket.set_permissions.assert_any_await(
            self.owner, overwrite=discord.PermissionOverwrite(view_channel=True, send_messages=True))
        self.ticket.set_permissions.assert_any_await(rank_one, read_messages=True, send_messages=False)
        self.ticket.send.assert_awaited_once_with("The Council reopened this ticket.")
        self.assertNotIn(flow.INTAKES, self.state)

    async def test_second_intake_reuses_an_existing_unresolved_card(self):
        flow.remember_notice(self.card, self.ticket.id)
        await flow.welcome(self.ticket, self.owner)
        await flow.on_details(self.ctx(self.details), self.ff)
        self.queue.send.assert_not_awaited()
        self.card.edit.assert_awaited_once()
        self.assertEqual(self.state[flow.OPEN], {14: 11})

    async def test_migration_consolidates_generic_and_routed_notices(self):
        legacy = NS(id=1546995419639185408)
        old_card = self.msg(15, legacy, self.bot)
        self.state[flow.OPEN] = {14: 11, 15: 11}
        async def history(**kwargs):
            yield self.details
        self.ticket.history = history
        async def find(guild, mid, **kwargs):
            return self.card if mid == 14 else old_card
        with patch.object(flow, "find_notice", side_effect=find):
            await flow.migrate_queue(self.guild, self.ff)
        self.assertTrue(self.card.edit.await_args.kwargs["content"].startswith("# 🎁 Farmmas Prize collection"))
        old_card.delete.assert_awaited_once()
        self.queue.send.assert_not_awaited()
        self.assertEqual(self.state[flow.OPEN], {14: 11})
        self.assertEqual(self.state[flow.LOCATIONS], {14: flow.QUEUE_ID})
