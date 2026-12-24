import ast
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

import discord

from commands import reaction_roles as rr
from id_bundle import FF


def iterate(items):
    async def iterator():
        for item in items:
            yield item
    return iterator()


def perms(**flags):
    result = discord.Permissions.none()
    result.update(**flags)
    return result


class ReactionRolesTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sync = rr.ReactionRoles()
        self.role = NS(id=222, permissions=perms(), is_assignable=lambda: True)
        self.other = NS(id=333, permissions=perms(), is_assignable=lambda: True)
        self.staff = NS(id=444, permissions=perms(manage_roles=True), is_assignable=lambda: True)
        self.roles = {r.id: r for r in (self.role, self.other, self.staff)}
        self.user_roles = set()

        async def give(role, **_):
            self.user_roles.add(role.id)

        async def revoke(role, **_):
            self.user_roles.discard(role.id)

        self.member = NS(id=17, bot=False, guild_permissions=perms(), get_role=lambda r: r if r in self.user_roles else None,
                         add_roles=AsyncMock(side_effect=give), remove_roles=AsyncMock(side_effect=revoke))
        self.author = NS(id=99, guild_permissions=perms(manage_roles=True))
        self.rules = [self.rule("100 🔔 222")]
        self.config = NS(history=Mock(side_effect=lambda **_: iterate(self.rules)))
        self.panel = NS(fetch_message=AsyncMock(), permissions_for=lambda _: perms(manage_messages=True))
        self.guild = NS(
            id=FF.guild, owner_id=99, me=NS(guild_permissions=perms(manage_roles=True)),
            get_role=self.roles.get, get_member={17: self.member, 99: self.author}.get,
            get_channel={rr.CONFIG_CHANNEL_ID: self.config, rr.PANEL_CHANNEL_ID: self.panel}.get,
            fetch_channel=AsyncMock(), fetch_member=AsyncMock(),
        )
        self.member.guild = self.guild
        self.event = NS(guild_id=FF.guild, channel_id=rr.PANEL_CHANNEL_ID,
                        message_id=100, member=self.member, emoji="🔔", event_type="REACTION_ADD")

    def rule(self, body, *, uid=99, webhook_id=None):
        return NS(content=body, author=NS(id=uid), webhook_id=webhook_id)

    def reactor_list(self, emoji, users, *, me=False):
        return NS(emoji=emoji, me=me, users=Mock(side_effect=lambda **_: iterate(users)))

    def post(self, *reactions):
        return NS(reactions=list(reactions), add_reaction=AsyncMock(), remove_reaction=AsyncMock())

    async def test_reaction_fast_path_uses_no_panel_fetch_and_skips_existing_roles(self):
        await self.sync.on_reaction(self.event)
        await self.sync.on_reaction(self.event)
        self.config.history.assert_called_once_with(limit=None)
        self.panel.fetch_message.assert_not_awaited()
        self.guild.fetch_member.assert_not_awaited()
        self.member.add_roles.assert_awaited_once_with(self.role, reason="Configured reaction role")

    async def test_ignores_other_channels_guilds_and_bots(self):
        for change in ({"channel_id": 2}, {"guild_id": 2}, {"member": NS(bot=True)}):
            await self.sync.on_reaction(NS(**(vars(self.event) | change)))
        self.config.history.assert_not_called()
        self.member.add_roles.assert_not_awaited()

    async def test_invalidated_mapping_is_not_used(self):
        await self.sync.mappings(self.guild)
        self.rules = []
        self.sync.invalidate(FF.guild, rr.CONFIG_CHANNEL_ID)
        await self.sync.on_reaction(self.event)
        self.assertEqual(self.config.history.call_count, 2)
        self.member.add_roles.assert_not_awaited()

    async def test_only_current_role_managers_can_configure_non_staff_roles(self):
        self.rules = [self.rule("100 🔔 222", uid=17),
                      self.rule("100 🔔 333", webhook_id=5),
                      self.rule("100 🔔 444"),
                      self.rule("malformed rule")]
        await self.sync.on_reaction(self.event)
        self.member.add_roles.assert_not_awaited()

    async def test_missed_reactions_repaired_once_per_message_and_only_missing(self):
        self.rules += [self.rule("100 🔔 333"), self.rule("100 👋 333")]
        self.user_roles.add(222)
        hit = self.reactor_list("🔔", [self.member, NS(id=2, bot=True)])
        duplicate = self.reactor_list("👋", [self.member])
        unconfigured = self.reactor_list("🎉", [self.member])
        post = self.post(hit, duplicate, unconfigured)
        self.panel.fetch_message.return_value = post
        self.assertEqual(await self.sync.repair(self.guild), 1)
        self.panel.fetch_message.assert_awaited_once_with(100)
        post.add_reaction.assert_awaited_once_with(rr.CLEAR_EMOJI)
        self.guild.fetch_member.assert_not_awaited()
        unconfigured.users.assert_not_called()
        self.member.add_roles.assert_awaited_once_with(self.other, reason="Configured reaction role")

    async def test_repair_with_no_matching_reactions_does_not_grant_a_stale_role(self):
        self.rules.append(self.rule("101 👋 333"))
        self.panel.fetch_message.side_effect = [
            self.post(self.reactor_list("🔔", [self.member])),
            self.post(),
        ]
        self.assertEqual(await self.sync.repair(self.guild), 1)
        self.member.add_roles.assert_awaited_once_with(self.role, reason="Configured reaction role")

    async def test_renamed_custom_emoji_still_matches(self):
        self.rules = [self.rule("100 <:old:456> 222")]
        self.event.emoji = discord.PartialEmoji(name="new", id=456)
        await self.sync.on_reaction(self.event)
        self.member.add_roles.assert_awaited_once()

    async def test_x_removes_a_staff_granted_role_even_without_a_role_reaction(self):
        self.user_roles.update({222, 333})
        self.event.emoji = rr.CLEAR_EMOJI
        post = self.post(self.reactor_list(rr.CLEAR_EMOJI, [self.member], me=True),
                         self.reactor_list("🎉", [self.member, NS(id=21)]))
        self.panel.fetch_message.return_value = post
        self.assertTrue(await self.sync.on_reaction(self.event))
        self.assertEqual(self.user_roles, {333})
        self.assertEqual([c.args for c in post.remove_reaction.await_args_list],
                         [("🎉", self.member), (rr.CLEAR_EMOJI, self.member)])

    async def test_x_keeps_a_role_claimed_on_another_post(self):
        self.user_roles.add(222)
        self.rules.append(self.rule("101 👋 222"))
        self.event.emoji = rr.CLEAR_EMOJI
        here = self.post(self.reactor_list(rr.CLEAR_EMOJI, [self.member], me=True))
        elsewhere = self.post(self.reactor_list("👋", [self.member]))
        self.panel.fetch_message.side_effect = [here, elsewhere]
        await self.sync.on_reaction(self.event)
        self.member.remove_roles.assert_not_awaited()
        here.remove_reaction.assert_awaited_once_with(rr.CLEAR_EMOJI, self.member)
        elsewhere.remove_reaction.assert_not_awaited()

    async def test_x_without_manage_messages_does_not_partly_revoke(self):
        self.user_roles.add(222)
        self.event.emoji = rr.CLEAR_EMOJI
        self.panel.permissions_for = lambda _: perms()
        with self.assertLogs(rr.log, "WARNING"):
            await self.sync.on_reaction(self.event)
        self.member.remove_roles.assert_not_awaited()
        self.panel.fetch_message.assert_not_awaited()

    async def test_missed_x_is_retried_and_does_not_restore_a_cleared_role(self):
        self.user_roles.add(222)
        x = self.reactor_list(rr.CLEAR_EMOJI, [self.member], me=True)
        post = self.post(x, self.reactor_list("🔔", [self.member]))
        self.panel.fetch_message.return_value = post
        self.assertEqual(await self.sync.repair(self.guild), 0)
        self.assertEqual(self.user_roles, set())
        self.member.add_roles.assert_not_awaited()
        post.add_reaction.assert_not_awaited()
        self.assertEqual(post.remove_reaction.await_args.args, (rr.CLEAR_EMOJI, self.member))

    async def test_x_on_unconfigured_message_does_nothing(self):
        self.user_roles.add(222)
        self.event.message_id = 999
        self.event.emoji = rr.CLEAR_EMOJI
        await self.sync.on_reaction(self.event)
        self.member.remove_roles.assert_not_awaited()
        self.panel.fetch_message.assert_not_awaited()

    async def test_greg_routes_additions_to_the_fast_path(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / "greg3.py").read_text())
        node = next(n for n in tree.body if getattr(n, "name", "") == "on_raw_reaction_add")
        node.decorator_list = []
        context = NS()
        env = dict(CHANNEL_ID_DONT_RESPOND=999, RUN_AUTO_COMMANDS=True, Context=lambda: context,
                   reaction_roles_enabled=lambda: True, client=NS(get_guild=lambda _: None))
        exec(compile(ast.Module(body=[node], type_ignores=[]), "greg3.py", "exec"), env)
        with patch.object(rr.reaction_roles, "on_reaction", new=AsyncMock()) as fast:
            await env["on_raw_reaction_add"](self.event)
        fast.assert_awaited_once_with(self.event)
