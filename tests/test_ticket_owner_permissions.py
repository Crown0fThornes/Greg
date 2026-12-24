from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

import discord

from ticket_manager import _open_ticket, RANK_ONE_ROLE_ID, repair_open_rank_one_tickets


class TicketOwnerPermissionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rank = discord.Object(id=RANK_ONE_ROLE_ID)
        self.owner = discord.Object(id=123)
        self.owner.roles = [self.rank]
        self.owner.display_name = "Ticket Owner"
        self.default = discord.Object(id=1)
        self.mission = NS(send=AsyncMock())
        self.guild = NS(id=1, default_role=self.default, get_role=lambda _: self.rank,
                        get_member=lambda uid: self.owner if uid == self.owner.id else None,
                        fetch_channel=AsyncMock(return_value=self.mission),
                        create_text_channel=AsyncMock())
        self.ff = NS(mission_control_channel=999)
        self.open = NS(id=10, overwrites={self.rank: discord.PermissionOverwrite(
            view_channel=True, send_messages=False)})

    def ticket(self, tid, topic, category, *, send=None):
        owner_rights = discord.PermissionOverwrite(view_channel=True, send_messages=send,
                                                    attach_files=False)
        return Mock(spec=discord.TextChannel, id=tid, topic=topic, category_id=category,
                    overwrites_for=Mock(return_value=owner_rights),
                    permissions_for=Mock(return_value=NS(send_messages=False)),
                    set_permissions=AsyncMock())

    async def test_open_grants_member_write_at_creation_without_relaxing_role(self):
        channel = self.ticket(10, "123", self.open.id)
        self.guild.create_text_channel.return_value = channel
        with patch("ticket_manager.category_snapshot", new=AsyncMock(return_value=([self.open], []))), \
             patch("ticket_manager.get_all_closed_tickets", new=AsyncMock(return_value=[])), \
             patch("ticket_manager.ensure_category_capacity", new=AsyncMock(return_value=self.open)), \
             patch("ticket_flow.welcome", new=AsyncMock()):
            await _open_ticket(None, self.owner, self.guild, self.ff)
        overwrites = self.guild.create_text_channel.await_args.kwargs["overwrites"]
        self.assertTrue(overwrites[self.owner].view_channel)
        self.assertTrue(overwrites[self.owner].send_messages)
        self.assertFalse(overwrites[self.default].view_channel)
        self.assertFalse(overwrites[self.rank].send_messages)
        channel.set_permissions.assert_any_await(self.rank, read_messages=True, send_messages=False)
        self.assertNotIn(self.owner, [call.args[0] for call in channel.set_permissions.await_args_list])

    async def test_startup_repairs_only_open_rank_one_owner_and_preserves_explicit_denies(self):
        blocked = self.ticket(100, "123", self.open.id)
        manually_muted = self.ticket(101, "123", self.open.id, send=False)
        archived = self.ticket(102, "123", 20)
        unrelated = self.ticket(103, "234", self.open.id)
        channels = [blocked, manually_muted, archived, unrelated]
        with patch("ticket_manager.category_snapshot",
                   new=AsyncMock(return_value=([self.open], channels))):
            await repair_open_rank_one_tickets(self.guild)
        blocked.set_permissions.assert_awaited_once()
        call = blocked.set_permissions.await_args
        self.assertEqual(call.args[0], self.owner)
        self.assertTrue(call.kwargs["overwrite"].send_messages)
        self.assertFalse(call.kwargs["overwrite"].attach_files)
        for untouched in (manually_muted, archived, unrelated):
            untouched.set_permissions.assert_not_awaited()
