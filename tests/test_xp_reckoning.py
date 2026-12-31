"""Exercise Greg's scheduled XP reckoning without touching live user data."""
import ast
from datetime import datetime
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

import custom_types
from custom_types import Neighbor, Item
from commands import counting_scores, monthly_community_prizes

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

    async def run_reckoning(self, month, balances):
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
            "datetime": NS(datetime=NS(now=lambda: datetime(2027, month, 2, 0, 1))),
            "FF": NS(guild=FF_GUILD, bot_channel=123),
            "asyncio": NS(sleep=AsyncMock()),
        })

        async def send(message):
            if month == 1 and message.startswith("<@"):
                self.assertTrue(self.flag.is_file())
                self.assertTrue(all(member.XP == 0 for member in members.values()))

        channel = NS(send=AsyncMock(side_effect=send))
        guild = NS(fetch_channel=AsyncMock(return_value=channel))
        client = NS(get_guild=lambda _: guild)
        captured = []
        was_enabled = self.flag.is_file()
        def snapshot_before_reset(_, records):
            captured.extend(member.XP for member in records)
            self.assertEqual(self.flag.is_file(), was_enabled)
        snapshot = Mock(side_effect=snapshot_before_reset)
        with (
            patch.object(counting_scores, "monthly_rewards", new=AsyncMock()) as monthly,
            patch.object(monthly_community_prizes, "snapshot_xp_leaderboard", snapshot),
        ):
            await namespace["xp_reset"](client)
            monthly.assert_awaited_once_with(client)
            snapshot.assert_called_once()
        self.assertEqual(captured, balances, "December's leaderboard is frozen before any reset")
        for i, member in members.items():
            self.assertEqual(member.legacyXP, 5000 + i)
            self.assertIsNone(member.get_item_of_name("Best Level This Month"))
            self.assertIsNotNone(member.get_item_of_name("Pings Off"))
        return list(members.values())

    async def test_january_sets_every_current_xp_to_exact_zero(self):
        members = await self.run_reckoning(1, [0, 1, 71, 1000, 1000000])
        self.assertEqual([m.XP for m in members], [0] * 5)
        self.assertEqual([m.get_level() for m in members], [0] * 5)
        self.assertTrue(self.flag.is_file())
        members[0].increase_XP(700)
        self.assertEqual((members[0].XP, members[0].legacyXP), (700, 5701))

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
        for month, expected in [(1, annual), (2, regular), (12, regular)]:
            channel = NS(send=AsyncMock(return_value="warning"))
            guild = NS(fetch_channel=AsyncMock(return_value=channel))
            leaderboard = AsyncMock()
            namespace = command_functions("reckoning_warning", namespace={
                "Neighbor": Mock(),
                "datetime": NS(datetime=NS(now=lambda: datetime(2027, month, 1, 0, 1))),
                "FF": NS(guild=FF_GUILD, bot_channel=123),
                "Context": lambda target: target,
                "leaderboard": leaderboard,
            })
            await namespace["reckoning_warning"](NS(get_guild=lambda _: guild))
            channel.send.assert_awaited_once_with(expected)
            leaderboard.assert_awaited_once()
            self.assertFalse(self.flag.exists(), "the warning must not activate tracking")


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


if __name__ == "__main__":
    unittest.main()
