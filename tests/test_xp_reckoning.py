"""Exercise Greg's scheduled XP reckoning without touching live user data."""
import ast
from datetime import datetime
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

import custom_types
from custom_types import Neighbor, Item
from commands import counting_scores, inactive_xp_cleanup, monthly_community_prizes, monthly_family_xp

SOURCE = Path(__file__).resolve().parents[1] / "commands" / "commands.py"
FF_GUILD = 647883751853916162


def command_functions(*names, namespace):
    tree = ast.parse(SOURCE.read_text())
    funcs = []
    for name in names:
        node = next(node for node in tree.body if getattr(node, "name", None) == name)
        node.decorator_list = []
        funcs.append(node)
    exec(compile(ast.Module(body=funcs, type_ignores=[]), str(SOURCE), "exec"), namespace)
    return namespace


class XPReckoningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.flag = Path(tmp.name) / "data" / "legacy_xp_tracking.enabled"
        marker = patch.object(custom_types, "LEGACY_XP_TRACKING_FLAG", self.flag)
        marker.start()
        self.addCleanup(marker.stop)
        history = patch.object(inactive_xp_cleanup, "STATE_PATH", Path(tmp.name) / "inactive.json")
        history.start()
        self.addCleanup(history.stop)

    async def run_reckoning(self, month, balances, *, year=2027, reset_legacy=False):
        members = {}
        for i, xp in enumerate(balances, 1):
            member = Neighbor(i, FF_GUILD, link=False)
            member.XP = xp
            member.legacyXP = 5000 + i
            member.inventory = [
                Item("Best Level This Month", "xp", -1, level=20),
                Item("Pings Off", "setting", -1),
            ]
            members[i] = member

        class DetachedNeighbors:
            @staticmethod
            def read_all_neighbors():
                return list(members.values())

            def __new__(cls, uid, family):
                return members[uid]

            get_XP_for_level = staticmethod(Neighbor.get_XP_for_level)

        namespace = command_functions("strip", "xp_reset", namespace={
            "Neighbor": DetachedNeighbors,
            "datetime": NS(datetime=NS(now=lambda: datetime(year, month, 2, 0, 1))),
            "FF": NS(guild=FF_GUILD, bot_channel=123),
            "asyncio": NS(sleep=AsyncMock()),
        })

        async def send(message):
            if month == 1 and message.startswith("<@"):
                self.assertTrue(self.flag.is_file())
                self.assertTrue(all(member.XP == 0 for member in members.values()))
                if reset_legacy:
                    self.assertTrue(all(member.legacyXP == 0 for member in members.values()))

        channel = NS(send=AsyncMock(side_effect=send))
        guild = NS(id=FF_GUILD, fetch_channel=AsyncMock(return_value=channel),
                   get_member=lambda uid: members.get(uid))
        client = NS(get_guild=lambda _: guild)
        snapshot = Mock(side_effect=AssertionError("Reset must not create or replace prize eligibility"))
        with (
            patch.object(counting_scores, "monthly_rewards", new=AsyncMock()) as monthly,
            patch.object(monthly_community_prizes, "snapshot_xp_leaderboard", snapshot),
        ):
            await namespace["xp_reset"](client)
            monthly.assert_awaited_once_with(client)
            snapshot.assert_not_called()
        for i, member in members.items():
            self.assertEqual(member.legacyXP, 0 if reset_legacy else 5000 + i)
            self.assertIsNone(member.get_item_of_name("Best Level This Month"))
            self.assertIsNotNone(member.get_item_of_name("Pings Off"))
        return list(members.values())

    async def test_january_2027_sets_current_and_legacy_xp_to_exact_zero(self):
        members = await self.run_reckoning(1, [0, 1, 71, 1000, 1000000], reset_legacy=True)
        self.assertEqual([m.XP for m in members], [0] * 5)
        self.assertEqual([m.get_level() for m in members], [0] * 5)
        self.assertTrue(self.flag.is_file())
        members[0].increase_XP(700)
        self.assertEqual((members[0].XP, members[0].legacyXP), (700, 700))

    async def test_january_2027_retry_never_clears_legacy_again(self):
        await self.run_reckoning(1, [1000], reset_legacy=True)
        members = await self.run_reckoning(1, [5000])
        self.assertEqual((members[0].XP, members[0].legacyXP), (0, 5001))

    async def test_future_ultra_reckonings_preserve_legacy_xp(self):
        custom_types.enable_legacy_xp_tracking()
        members = await self.run_reckoning(1, [10000], year=2028)
        self.assertEqual((members[0].XP, members[0].legacyXP), (0, 5001))

    async def test_missed_first_reset_never_clears_legacy_in_future_year(self):
        self.assertFalse(self.flag.exists())
        members = await self.run_reckoning(1, [10000], year=2028)
        self.assertEqual((members[0].XP, members[0].legacyXP), (0, 5001))

    async def test_other_months_do_not_activate_legacy_early(self):
        await self.run_reckoning(2, [1000])
        self.assertFalse(self.flag.exists())

    async def test_other_months_retain_original_reckoning(self):
        balances = [0, 1, 71, 1000, 1000000]
        custom_types.enable_legacy_xp_tracking()
        for month in range(2, 13):
            with self.subTest(month=month):
                members = await self.run_reckoning(month, balances)
                self.assertEqual(
                    [m.XP for m in members],
                    [counting_scores.reckoning_score(xp) for xp in balances],
                )


    async def test_warning_uses_approved_annual_message_and_preserves_monthly(self):
        regular = (
            "**The reckoning is upon you! @everyone**\n"
            "In one day, the reckoning will ensue. To level the playing field without making everyone start from scratch, each person's level is cut in half at the beginning of each month!\n"
            "The reckoning is a monthly natural disaster aligned with the moon cycle that I cannot prevent and have no control over.\n"
            "It may be wise to spend your levels before the reckoning, and I have plenty of great deals in my `$rss`!\n\n"
            "-# Notably, a reduction in half of one's levels results in a much worse reduction in XP, since each level up is worth more XP than the last."
        )
        annual = (
            "**The Ultra Reckoning is upon you! @everyone**\n"
            "In one day, the Ultra Reckoning will ensue. To start the new year on a level playing field, everyone's current XP will be reset to 0!\n\n"
            "It may be wise to spend your levels before the Ultra Reckoning, and I have plenty of great deals in my `$rss`!"
        )
        # Before the inaugural Ultra Reckoning, never score old XP.
        # After it completes, all subsequent monthly warnings (including
        # future January warnings) include the family standings.
        for year, month, expected, activated in [
            (2027, 1, annual, False),
            (2027, 2, regular, False),  # missed reset: don't score old XP
            (2027, 2, regular, True),
            (2027, 12, regular, True),
            (2028, 1, annual, True),
        ]:
            if activated:
                custom_types.enable_legacy_xp_tracking()
            else:
                self.flag.unlink(missing_ok=True)
            channel = NS(send=AsyncMock(return_value="warning"))
            guild = NS(fetch_channel=AsyncMock(return_value=channel))
            snapshot = [object()]
            leader = Mock()
            leader.read_all_neighbors.return_value = snapshot
            leaderboard = AsyncMock()
            namespace = command_functions("reckoning_warning", namespace={
                "Neighbor": leader,
                "datetime": NS(datetime=NS(now=lambda: datetime(year, month, 1, 0, 1))),
                "FF": NS(guild=FF_GUILD, bot_channel=123),
                "Context": lambda target: target,
                "leaderboard": leaderboard,
            })
            with (
                patch.object(monthly_family_xp, "announce_xp_family_standings", new=AsyncMock()) as announce,
                patch.object(monthly_community_prizes, "snapshot_xp_leaderboard") as prize_snapshot,
            ):
                await namespace["reckoning_warning"](NS(get_guild=lambda _: guild))
                prize_snapshot.assert_called_once_with(guild, snapshot, now=datetime(year, month, 1, 0, 1))
                self.assertIs(prize_snapshot.call_args.args[1], snapshot)
                if activated:
                    announce.assert_awaited_once_with(guild, channel, snapshot)
                else:
                    announce.assert_not_awaited()
            channel.send.assert_awaited_once_with(expected)
            leaderboard.assert_awaited_once()
            self.assertIs(leaderboard.call_args.kwargs["neighbors_snapshot"], snapshot)
            leader.read_all_neighbors.assert_called_once_with()
            self.assertEqual(self.flag.exists(), activated, "the warning must not change activation")


class LegacyXPTests(unittest.TestCase):
    def test_persistent_positive_credits_only_after_activation(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            files = [str(data / f"neighbors{i}.txt") for i in range(10)]
            for path in files:
                Path(path).touch()
            flag = data / "legacy_xp_tracking.enabled"
            with (
                patch.object(custom_types, "fNeighbors_names", files),
                patch.object(custom_types, "LEGACY_XP_TRACKING_FLAG", flag),
            ):
                n = Neighbor(11, FF_GUILD)
                n.set_XP(100)
                n.set_legacy_XP(500)
                n.increase_XP(30)
                self.assertEqual((n.get_XP(), n.get_legacyXP()), (130, 500))
                custom_types.enable_legacy_xp_tracking()
                self.assertTrue(flag.exists())

                # A new Neighbor instance reads the same saved data.
                n = Neighbor(11, FF_GUILD)
                n.increase_XP(200)
                n.increase_XP(-10)
                n.increase_XP(0)
                self.assertEqual((n.get_XP(), n.get_legacyXP()), (320, 700))

                namespace = command_functions("strip", namespace={"Neighbor": Neighbor})
                namespace["strip"](n, levels=1)
                self.assertEqual(n.get_legacyXP(), 700)
                namespace["strip"](n, xp=10)
                self.assertEqual(n.get_legacyXP(), 700)
                n.set_XP(0)
                custom_types.enable_legacy_xp_tracking()
                n = Neighbor(11, FF_GUILD)
                n.increase_XP(15)
                self.assertEqual((n.get_XP(), n.get_legacyXP()), (15, 715))


class LevelUpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        marker = patch.object(custom_types, "LEGACY_XP_TRACKING_FLAG", Path(tmp.name) / "enabled")
        marker.start()
        self.addCleanup(marker.stop)
        custom_types.enable_legacy_xp_tracking()

        self.neighbor = Neighbor(11, FF_GUILD, link=False)
        self.neighbor.XP = 0
        self.neighbor.legacyXP = 500
        self.neighbor.inventory = []
        self.channel = NS(send=AsyncMock())
        self.context = NS(
            guild=NS(
                fetch_member=AsyncMock(return_value=NS(id=11, display_name="Test Neighbor")),
                fetch_channel=AsyncMock(return_value=self.channel),
            ),
            ID_bundle=NS(bot_channel=123),
        )
        self.namespace = command_functions("inc_xp", "strip", namespace={
            "Neighbor": Neighbor,
            "Item": Item,
            "time": time,
            "chance": lambda _: False,
            "random": NS(choice=lambda values: values[0]),
        })

    async def gain(self, amount):
        await self.namespace["inc_xp"](self.neighbor, amount, self.context)

    def best(self):
        return self.neighbor.get_item_of_name("Best Level This Month")

    def boosts(self):
        return [int(item.get_value("boost"))
                for item in self.neighbor.get_items_of_type("milestone_boost")]

    async def test_first_level_up_after_reset_initializes_monthly_record(self):
        await self.gain(100)
        self.assertEqual(self.neighbor.XP, 100)
        self.assertEqual(self.neighbor.legacyXP, 600)
        self.assertEqual(self.best().get_value("level"), 1)
        self.assertEqual(self.best().get_value("free_count"), 0)
        self.assertEqual(self.best().get_value("hidden"), "true")
        self.channel.send.assert_awaited_once_with("Test Neighbor has advanced to level 1!")

    async def test_sublevel_gain_initializes_monthly_record_without_notification(self):
        await self.gain(1)
        self.assertEqual(self.best().get_value("level"), 0)
        self.assertEqual(self.neighbor.legacyXP, 501)
        self.channel.send.assert_not_awaited()

    async def test_milestone_booster_not_awarded_again_after_spending(self):
        level4 = Neighbor.get_XP_for_level(4) + 1
        level5 = Neighbor.get_XP_for_level(5) + 1
        self.neighbor.set_XP(level4)
        self.neighbor.bestow_item(Item("Best Level This Month", "monthly", -1, level=4,
                                      free_count=2, hidden="true"))
        await self.gain(level5 - level4)
        self.assertEqual(self.boosts(), [5])
        self.assertEqual(self.best().get_value("level"), 5)
        self.assertEqual(self.best().get_value("free_count"), 2)
        self.assertIn("You reached level 5 so you will get 5% extra xp per message for 72 hours.",
                      [call.args[0] for call in self.channel.send.await_args_list])
        self.namespace["strip"](self.neighbor, xp=level5 - level4)
        self.channel.send.reset_mock()
        await self.gain(level5 - level4)
        self.assertEqual(self.boosts(), [5])
        self.assertEqual(self.channel.send.await_count, 1)
        self.assertEqual(self.best().get_value("free_count"), 2)

        # A distinct new milestone is still awarded normally.
        level10 = Neighbor.get_XP_for_level(10) + 1
        await self.gain(level10 - level5)
        self.assertEqual(self.boosts(), [5, 10])
        self.assertEqual(self.best().get_value("level"), 10)

    async def test_first_milestone_after_reset_with_no_record(self):
        level5 = Neighbor.get_XP_for_level(5) + 1
        await self.gain(level5)
        self.assertEqual(self.boosts(), [5])
        self.assertEqual(self.best().get_value("level"), 5)
        self.assertEqual(self.best().get_value("free_count"), 0)

    async def test_old_monthly_record_retains_high_and_backfills_free_count(self):
        self.neighbor.bestow_item(Item("Best Level This Month", "monthly", -1,
                                      level=20, hidden="true"))
        await self.gain(100)
        self.assertEqual(self.best().get_value("level"), 20)
        self.assertEqual(self.best().get_value("free_count"), 0)
        self.assertEqual(self.boosts(), [])

    async def test_discord_announcement_failure_cannot_duplicate_or_lose_award(self):
        level4 = Neighbor.get_XP_for_level(4) + 1
        level5 = Neighbor.get_XP_for_level(5) + 1
        self.neighbor.set_XP(level4)
        self.channel.send.side_effect = RuntimeError("Discord unavailable")
        with self.assertRaises(RuntimeError):
            await self.gain(level5 - level4)
        self.assertEqual(self.boosts(), [5])
        self.assertEqual(self.best().get_value("level"), 5)

        self.namespace["strip"](self.neighbor, xp=level5 - level4)
        self.channel.send.side_effect = None
        await self.gain(level5 - level4)
        self.assertEqual(self.boosts(), [5])


if __name__ == "__main__":
    unittest.main()
