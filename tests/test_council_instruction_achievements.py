import asyncio
import ast
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

import discord
from custom_types import Item
from commands import council_instruction_achievements as ca

PLAYER = 100
OTHER = 101


def catalog(checked=(0, 0, 0), counts=(7, 10, 10)):
    steps = {}
    for rank, (count, done) in enumerate(zip(counts, checked), 1):
        for i in range(count):
            steps[rank * 1000 + i] = ca.Step(rank, frozenset({PLAYER} if i < done else ()))
    return ca.Catalog(steps, frozenset({11, 12, 13}))


def member(uid, council=True, bot=False, name="Player"):
    return NS(id=uid, bot=bot, display_name=name,
              roles=[NS(id=ca.COUNCIL_ROLE_ID)] if council else [])


class Inventory:
    def __init__(self):
        self.items = []

    def get_item_of_name(self, name):
        return next((item for item in self.items if item.name == name), None)

    def bestow_item(self, item):
        self.items.append(item)

    def update_item(self, updated):
        self.items[:] = [updated if item.name == updated.name else item for item in self.items]


class ProgressTests(unittest.TestCase):
    def test_current_points_and_thresholds(self):
        c = catalog()
        self.assertEqual(c.counts, {1: 7, 2: 10, 3: 10})
        self.assertEqual(c.possible, 57)
        self.assertEqual(c.thresholds, (1, 6, 15, 23, 40, 57))
        self.assertEqual(c.level(PLAYER), 0)
        for checked, points, level in [((1, 0, 0), 1, 1), ((7, 0, 0), 7, 2),
                                       ((0, 8, 0), 16, 3), ((7, 8, 0), 23, 4),
                                       ((0, 5, 10), 40, 5), ((6, 10, 10), 56, 5),
                                       ((7, 10, 10), 57, 6)]:
            with self.subTest(checked=checked):
                c = catalog(checked)
                self.assertEqual(c.points(PLAYER), points)
                self.assertEqual(c.level(PLAYER), level)

    def test_later_steps_more_valuable_without_prior_steps(self):
        self.assertEqual(catalog((0, 0, 1)).points(PLAYER), 3)
        self.assertEqual(catalog((0, 1, 0)).points(PLAYER), 2)
        self.assertEqual(catalog((1, 0, 0)).points(PLAYER), 1)
        self.assertEqual(catalog((0, 10, 10)).level(PLAYER), 5)

    def test_adding_or_removing_steps_rescales_and_requires_all_current_steps(self):
        c = catalog((7, 10, 10), (7, 10, 11))
        self.assertEqual(c.possible, 60)
        self.assertEqual(c.thresholds, (1, 6, 15, 24, 42, 60))
        self.assertEqual(c.level(PLAYER), 5)
        c = catalog((7, 10, 9), (7, 10, 9))
        self.assertEqual(c.possible, 54)
        self.assertEqual(c.level(PLAYER), 6)

    def test_empty_catalog_never_awards(self):
        self.assertEqual(catalog(counts=(0, 0, 0)).level(PLAYER), 0)

    def test_highwater_replaces_only_the_council_item_without_expiring(self):
        n = Inventory()
        old = Item("Existing Event", "event_emoji", -1, emoji="🎂", display="True")
        n.bestow_item(old)
        badge, upgraded = ca.award(n, 3)
        self.assertTrue(upgraded)
        self.assertEqual((badge.get_value('emoji'), badge.expiration), ("🐤", -1))
        self.assertEqual(ca.earned_level(Item.decode(badge.encode())), 3)
        self.assertEqual(ca.award(n, 2), (badge, False))
        badge, upgraded = ca.award(n, 6)
        self.assertTrue(upgraded)
        self.assertEqual(n.items, [old, badge])
        self.assertEqual(badge.get_value('emoji'), "🐓")
        self.assertEqual(ca.award(n, 5), (badge, False))
        self.assertFalse(badge.is_expired())

    def test_upgrade_keeps_intentional_display_preference(self):
        n = Inventory()
        old, _ = ca.award(n, 1)
        old.values['display'] = 'False'
        badge, upgraded = ca.award(n, 2)
        self.assertTrue(upgraded)
        self.assertFalse(badge.should_display_event_emoji())

    def test_progress_reports_retained_milestone_and_next_step(self):
        c = catalog((7, 8, 0))
        report = ca.format_progress(c, PLAYER, 4)
        self.assertIn('23/57 points', report)
        self.assertIn('Rank 2: 8/10 steps', report)
        self.assertIn('Next: 🐔 • 40 points', report)
        self.assertIn('Your earned rooster is permanent', ca.format_progress(c, PLAYER, 6))


async def iterate(items):
    for item in items:
        yield item


def react(*ids, emoji=ca.CHECK):
    return NS(emoji=emoji, count=len(ids), normal_count=len(ids), burst_count=0,
              users=lambda **kw: iterate([member(uid) for uid in ids]))


def thread(id, rank, messages=(), parent=ca.CHANNEL_ID, readable=True):
    return NS(id=id, parent_id=parent, name=("Brand New Council Member (Rank 1)" if rank == 1 else f"Rank {rank}"),
              history=lambda **kw: iterate(messages),
              permissions_for=lambda _: NS(view_channel=readable, read_message_history=readable))


def msg(id, *reacts):
    return NS(id=id, reactions=list(reacts))


class CatalogTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.a = thread(11, 1, [msg(1, react(ca.MARKER_ID, PLAYER)),
                               msg(2, react(OTHER)),
                               msg(3, react(ca.MARKER_ID, PLAYER, emoji="👍"))])
        self.b = thread(12, 2, [msg(4, react(ca.MARKER_ID, OTHER))])
        self.c = thread(13, 3, [msg(5, react(ca.MARKER_ID, PLAYER, OTHER))])
        self.active = [self.a, thread(999, 3, parent=12345)]
        self.archived = [self.b, self.c]
        self.private = []
        self.parent = NS(archived_threads=lambda **kw: iterate(self.private if kw.get('private') else self.archived),
                         permissions_for=lambda _: NS(manage_threads=True))
        self.guild = NS(id=ca.FF.guild, me=NS(id=1000), get_channel=lambda _: self.parent,
                        active_threads=AsyncMock(side_effect=lambda: self.active))

    async def test_only_owner_marked_check_messages_are_steps_and_owner_is_scored(self):
        c = await ca.collect_catalog(self.guild)
        self.assertEqual(set(c.steps), {1, 4, 5})
        self.assertEqual(c.possible, 6)
        self.assertEqual(c.points(PLAYER), 4)
        self.assertEqual(c.points(OTHER), 5)
        self.assertEqual(c.points(ca.MARKER_ID), 6)
        self.assertEqual(c.level(ca.MARKER_ID), 6)
        self.assertEqual(c.thread_ids, {11, 12, 13})

    async def test_missing_rank_fails_closed(self):
        self.archived.pop()
        with self.assertRaises(ca.IncompleteCatalog):
            await ca.collect_catalog(self.guild)

    async def test_private_archived_thread_fallback(self):
        self.archived.pop()
        self.private.append(self.c)
        c = await ca.collect_catalog(self.guild)
        self.assertEqual(c.thread_ids, {11, 12, 13})

    async def test_ambiguous_rank_fails_closed(self):
        self.archived.append(thread(14, 1))
        with self.assertRaises(ca.IncompleteCatalog):
            await ca.collect_catalog(self.guild)

    async def test_missing_permissions_does_not_create_false_perfection(self):
        self.archived[-1] = thread(13, 3, readable=False)
        with self.assertRaises(ca.IncompleteCatalog):
            await ca.collect_catalog(self.guild)

    async def test_normal_and_super_checks_are_deduplicated(self):
        users = {discord.ReactionType.normal: [member(ca.MARKER_ID), member(PLAYER)],
                 discord.ReactionType.burst: [member(PLAYER), member(OTHER)]}
        reaction = NS(emoji=ca.CHECK, count=4, normal_count=2, burst_count=2,
                      users=lambda **kw: iterate(users[kw['type']]))
        self.a.history = lambda **kw: iterate([msg(10, reaction)])
        c = await ca.collect_catalog(self.guild)
        self.assertEqual(c.steps[10].checked_by, {ca.MARKER_ID, PLAYER, OTHER})
        self.assertEqual(c.points(PLAYER), 4)

    async def test_check_variants_are_combined_without_double_credit(self):
        self.a.history = lambda **kw: iterate([
            msg(10, react(ca.MARKER_ID, PLAYER),
                react(PLAYER, OTHER, emoji=ca.CHECK + "\ufe0f"),
                react(999, emoji="☑️"))])
        c = await ca.collect_catalog(self.guild)
        self.assertEqual(c.steps[10].checked_by, {ca.MARKER_ID, PLAYER, OTHER})
        self.assertEqual(c.points(PLAYER), 4)
        self.assertEqual(c.points(OTHER), 6)
        self.assertNotIn(999, c.participants)

    async def test_missing_or_incomplete_count_details_do_not_hide_reactors(self):
        users = {discord.ReactionType.normal: [member(ca.MARKER_ID), member(PLAYER)],
                 discord.ReactionType.burst: [member(OTHER), member(102, bot=True)]}
        for normal, burst in ((0, 0), (2, 0), (0, 2)):
            with self.subTest(normal=normal, burst=burst):
                reaction = NS(emoji=ca.CHECK, count=4, normal_count=normal,
                              burst_count=burst, users=lambda **kw: iterate(users[kw['type']]))
                self.a.history = lambda **kw: iterate([msg(10, reaction)])
                c = await ca.collect_catalog(self.guild)
                self.assertEqual(c.steps[10].checked_by, {ca.MARKER_ID, PLAYER, OTHER})

    async def test_owner_all_27_existing_steps_earn_full_credit(self):
        self.a.history = lambda **kw: iterate([msg(100+i, react(ca.MARKER_ID)) for i in range(7)])
        self.b.history = lambda **kw: iterate([msg(200+i, react(ca.MARKER_ID, PLAYER)) for i in range(10)])
        self.c.history = lambda **kw: iterate([msg(300+i, react(ca.MARKER_ID, OTHER)) for i in range(10)])
        c = await ca.collect_catalog(self.guild)
        self.assertEqual(c.points(ca.MARKER_ID), 57)
        self.assertEqual(c.level(ca.MARKER_ID), 6)
        self.assertEqual(c.points(PLAYER), 20)
        self.assertEqual(c.points(OTHER), 30)
        self.assertIn("**57/57 points** | 🐓", ca.format_progress(c, ca.MARKER_ID, 0))

    async def test_removing_marker_removes_step_and_additions_are_discovered(self):
        self.a.history = lambda **kw: iterate([msg(1, react(PLAYER)), msg(6, react(ca.MARKER_ID))])
        c = await ca.collect_catalog(self.guild)
        self.assertEqual(set(c.steps), {4, 5, 6})
        self.assertEqual(c.points(PLAYER), 3)

    async def test_duplicate_active_and_archived_thread_not_double_counted(self):
        self.archived.append(self.a)
        c = await ca.collect_catalog(self.guild)
        self.assertEqual(c.possible, 6)


class AwardTests(unittest.IsolatedAsyncioTestCase):
    async def test_backfill_awards_once_to_council_not_non_council(self):
        c = ca.Catalog({1: ca.Step(1, frozenset({PLAYER, OTHER}))}, frozenset({11}))
        members = {PLAYER: member(PLAYER), OTHER: member(OTHER, council=False)}
        guild = NS(id=ca.FF.guild, get_member=members.get)
        n = Inventory()
        refresh = AsyncMock()
        with patch.object(ca, 'Neighbor', return_value=n) as neighbor:
            await ca.apply_catalog(guild, c, refresh)
            neighbor.assert_called_once_with(PLAYER, guild.id)
            self.assertEqual(ca.earned_level(n.items[0]), 6)
            self.assertEqual(len(n.items), 1)
            members[PLAYER].display_name = 'Player 🐓'
            refresh.reset_mock()
            await ca.apply_catalog(guild, c, refresh)
            refresh.assert_not_awaited()
            self.assertEqual(len(n.items), 1)

    async def test_refresh_retries_missing_badge_without_reaward(self):
        c = catalog((1, 0, 0))
        n = Inventory()
        ca.award(n, 1)
        guild = NS(id=ca.FF.guild, get_member=lambda uid: member(uid))
        refresh = AsyncMock()
        with patch.object(ca, 'Neighbor', return_value=n):
            await ca.apply_catalog(guild, c, refresh)
        refresh.assert_awaited_once()
        self.assertEqual(len(n.items), 1)

    async def test_server_owner_earns_badge_without_forbidden_nickname_edit(self):
        c = ca.Catalog({1: ca.Step(1, frozenset({ca.MARKER_ID}))}, frozenset({11}))
        guild = NS(id=ca.FF.guild, owner_id=ca.MARKER_ID, get_member=lambda uid: member(uid))
        inventory = Inventory()
        refresh = AsyncMock()
        with patch.object(ca, "Neighbor", return_value=inventory):
            await ca.apply_catalog(guild, c, refresh)
        self.assertEqual(ca.earned_level(inventory.items[0]), 6)
        refresh.assert_not_awaited()

    async def test_nickname_failure_does_not_block_later_members(self):
        c = ca.Catalog({1: ca.Step(1, frozenset({PLAYER, OTHER, ca.MARKER_ID}))}, frozenset({11}))
        inventories = {uid: Inventory() for uid in c.participants}
        guild = NS(id=ca.FF.guild, get_member=lambda uid: member(uid))
        refresh = AsyncMock(side_effect=[RuntimeError("nickname edit failed"), None, None])
        with patch.object(ca, "Neighbor", side_effect=lambda uid, _: inventories[uid]), self.assertLogs(ca.log, "WARNING"):
            await ca.apply_catalog(guild, c, refresh)
        self.assertEqual(refresh.await_count, 3)
        self.assertTrue(all(ca.earned_level(n.items[0]) == 6 for n in inventories.values()))

    async def test_failed_member_lookup_does_not_block_other_council_members(self):
        c = ca.Catalog({1: ca.Step(1, frozenset({PLAYER, OTHER, ca.MARKER_ID}))}, frozenset({11}))
        inventories = {uid: Inventory() for uid in c.participants}
        guild = NS(id=ca.FF.guild, get_member=lambda uid: None,
                   fetch_member=AsyncMock(side_effect=[
                       discord.HTTPException(NS(status=503, reason="Unavailable"), "Retry"),
                       member(OTHER), member(ca.MARKER_ID)]))
        refresh = AsyncMock()
        with patch.object(ca, "Neighbor", side_effect=lambda uid, _: inventories[uid]), self.assertLogs(ca.log, "WARNING"):
            await ca.apply_catalog(guild, c, refresh)
        self.assertEqual(refresh.await_count, 2)
        self.assertEqual(inventories[PLAYER].items, [])
        self.assertTrue(all(ca.earned_level(inventories[uid].items[0]) == 6 for uid in (OTHER, ca.MARKER_ID)))

    async def test_progress_command_owner_gets_credit_even_if_nickname_update_fails(self):
        c = ca.Catalog({1: ca.Step(1, frozenset({ca.MARKER_ID, OTHER}))}, frozenset({11}))
        inventories = {uid: Inventory() for uid in c.participants}
        guild = NS(id=ca.FF.guild, get_member=lambda uid: member(uid))
        refresh = AsyncMock(side_effect=RuntimeError("nickname edit failed"))
        coordinator = ca.Coordinator()
        context = NS(guild=guild, author=member(ca.MARKER_ID), send=AsyncMock())
        activator = inventories[ca.MARKER_ID]
        activator.ID = ca.MARKER_ID
        source = Path(__file__).resolve().parents[1] / "commands" / "commands.py"
        tree = ast.parse(source.read_text())
        fn = next(node for node in tree.body if getattr(node, "name", None) == "councilprogress")
        fn.decorator_list = []
        scope = dict(Neighbor=Inventory, Context=object, FF=ca.FF, set_nick=refresh)
        exec(compile(ast.Module(body=[fn], type_ignores=[]), str(source), "exec"), scope)
        with patch.object(ca, "coordinator", coordinator), patch.object(ca, "collect_catalog", new=AsyncMock(return_value=c)), patch.object(ca, "Neighbor", side_effect=lambda uid, _: inventories[uid]), self.assertLogs(ca.log, "WARNING"):
            await scope["councilprogress"](activator, context)
        self.assertIn("**1/1 points** | 🐓", context.send.await_args.args[0])
        self.assertEqual(ca.earned_level(activator.items[0]), 6)

    async def test_revision_changed_while_scanning_no_awards(self):
        coordinator = ca.Coordinator()
        c = catalog((7, 10, 10))
        async def scan(guild):
            coordinator._revision += 1
            return c
        with patch.object(ca, 'collect_catalog', side_effect=scan), patch.object(ca, 'apply_catalog', new=AsyncMock()) as apply:
            self.assertIsNone(await coordinator.refresh(NS(), AsyncMock()))
            apply.assert_not_awaited()

    async def test_partial_catalog_does_not_award_or_overwrite_verified_snapshot(self):
        coordinator = ca.Coordinator()
        old = catalog()
        coordinator.catalog = old
        with patch.object(ca, 'collect_catalog', side_effect=ca.IncompleteCatalog()), \
             patch.object(ca, 'apply_catalog', new=AsyncMock()) as apply, self.assertLogs(ca.log, 'WARNING'):
            self.assertIsNone(await coordinator.refresh(NS(), AsyncMock()))
            self.assertIs(coordinator.catalog, old)
            apply.assert_not_awaited()

    async def test_debounce_coalesces_multiple_reactions(self):
        coordinator = ca.Coordinator()
        g = NS()
        set_nick = AsyncMock()
        with patch.object(ca, 'REFRESH_DELAY_SECONDS', 0), \
             patch.object(coordinator, 'refresh', new=AsyncMock()) as refresh:
            coordinator.request(g, set_nick)
            coordinator.request(g, set_nick)
            coordinator.request(g, set_nick)
            await coordinator._refresh_task
        refresh.assert_awaited_once_with(g, set_nick)
