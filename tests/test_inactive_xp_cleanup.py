"""Exercise the Reckoning cleanup with temporary Neighbor shards."""
from datetime import datetime
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

import discord
import custom_types
from custom_types import Neighbor, Item
from commands import inactive_xp_cleanup as cleanup, counting_scores

from test_xp_reckoning import command_functions

FF = cleanup.FF_GUILD
OTHER = 1008089618090049678


def unknown_member(code=10007):
    return discord.NotFound(NS(status=404, reason="Not Found"), {"code": code, "message": "Unknown Member"})


def record(uid, xp, guild=FF):
    n = Neighbor(uid, guild, link=False)
    n.XP = xp
    n.legacyXP = 1234
    n.inventory = [Item("Pings Off", "setting", -1)]
    return n


class InactiveXPTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.files = [str(root / f"neighbors{i}.txt") for i in range(10)]
        for file in self.files:
            Path(file).touch()
        for marker in (
            patch.object(custom_types, "fNeighbors_names", self.files),
            patch.object(cleanup, "STATE_PATH", root / "inactive.json"),
            patch.object(custom_types, "LEGACY_XP_TRACKING_FLAG", root / "legacy.enabled"),
        ):
            marker.start()
            self.addCleanup(marker.stop)

    def save(self, *records):
        for n in records:
            n.push()

    def observe(self, month, records=None, year=2027):
        if records is None:
            records = Neighbor.read_all_neighbors()
        return cleanup.observe_reckoning(records, datetime(year, month, 2))

    def roster(self, *, present=(), remote=None, error=None):
        async def fetch(uid):
            if remote is not None and uid in remote:
                return NS(id=uid)
            raise error or unknown_member()
        return NS(id=FF, get_member=lambda uid: NS(id=uid) if uid in present else None,
                  fetch_member=AsyncMock(side_effect=fetch))

    def test_uses_displayed_level_not_zero_or_raw_xp_threshold(self):
        self.save(record(11, 0), record(21, 1), record(31, 71), record(41, 72),
                  record(51, 0, OTHER))
        self.assertEqual(self.observe(2)["streaks"], {"11": 1, "21": 1, "31": 1})
        # Higher level breaks a streak, and a missing row does too.
        self.assertEqual(self.observe(3, [record(11, 72), record(21, 2), record(61, 1)])["streaks"],
                         {"21": 2, "61": 1})
        self.assertEqual(self.observe(4, [record(11, 0), record(21, 0)])["streaks"],
                         {"11": 1, "21": 3})

    def test_monthly_retry_does_not_count_post_reset_or_advance_streak(self):
        self.assertIsNone(self.observe(1, [record(11, 0)]))
        self.assertFalse(cleanup.STATE_PATH.exists())
        self.assertEqual(self.observe(2, [record(11, 5000)])["streaks"], {})
        self.assertEqual(self.observe(2, [record(11, 0)])["streaks"], {})
        self.assertEqual(self.observe(3, [record(11, 0)])["streaks"], {"11": 1})
        self.assertEqual(self.observe(3, [record(11, 0)])["streaks"], {"11": 1})

    def test_missed_month_breaks_streak_and_year_rollover_does_not(self):
        self.assertEqual(self.observe(11, [record(11, 0)])["streaks"], {"11": 1})
        self.assertEqual(self.observe(12, [record(11, 0)])["streaks"], {"11": 2})
        self.assertEqual(self.observe(1, [record(11, 0)], year=2028)["streaks"], {"11": 3})
        self.assertEqual(self.observe(3, [record(11, 0)], year=2028)["streaks"], {"11": 1})

    async def test_only_three_observations_and_confirmed_departure_delete(self):
        self.save(record(11, 42), record(21, 0), record(31, 60), record(41, 0),
                  record(11, 100, OTHER), record(51, 1000))
        guild = self.roster(present=(21,), remote=(31,))
        for month in (2, 3):
            self.assertEqual(await cleanup.prune_departed(guild, self.observe(month)), [])
        guild.fetch_member.assert_not_awaited()
        # Fresh gain during cleanup must protect another otherwise eligible row.
        state = self.observe(4)
        Neighbor(41, FF).set_XP(500)
        removed = await cleanup.prune_departed(guild, state)
        self.assertEqual(removed, [11])
        self.assertEqual({(n.ID, n.family) for n in Neighbor.read_all_neighbors()},
                         {(21, FF), (31, FF), (41, FF), (51, FF), (11, OTHER)})
        self.assertNotIn("11", cleanup._load_state()["streaks"])
        # New records do not inherit a departed record's streak.
        self.save(record(11, 0))
        self.assertEqual(self.observe(5)["streaks"]["11"], 1)

    async def test_membership_errors_fail_closed(self):
        self.save(record(11, 0))
        state = None
        for month in (2, 3, 4):
            state = self.observe(month)
        for error in (
            unknown_member(10004),
            discord.Forbidden(NS(status=403, reason="Forbidden"), "Missing access"),
            TimeoutError("network timeout"),
        ):
            self.assertEqual(await cleanup.prune_departed(self.roster(error=error), state), [])
            self.assertEqual(len(Neighbor.read_all_neighbors()), 1)
        self.assertEqual(await cleanup.prune_departed(self.roster(), state), [11])

    async def test_membership_cache_rejoin_veto_after_http_lookup(self):
        self.save(record(11, 0))
        state = None
        for month in (2, 3, 4):
            state = self.observe(month)
        guild = self.roster()
        from unittest.mock import Mock
        guild.get_member = Mock(side_effect=[None, NS(id=11)])
        self.assertEqual(await cleanup.prune_departed(guild, state), [])
        self.assertEqual(len(Neighbor.read_all_neighbors()), 1)

    def test_corrupt_state_cannot_qualify_a_record(self):
        cleanup.STATE_PATH.write_text('{"month":24276,"streaks":{"11":99}}')
        with self.assertRaises(ValueError):
            self.observe(2, [record(11, 0)])
        self.assertEqual(cleanup.STATE_PATH.read_text(), '{"month":24276,"streaks":{"11":99}}')

    async def test_scheduled_reset_one_time_cleanup_then_only_ultra(self):
        self.save(record(11, 0), record(21, 1000))
        channel = NS(send=AsyncMock())
        guild = self.roster()
        guild.fetch_channel = AsyncMock(return_value=channel)
        client = NS(get_guild=lambda _: guild)

        async def reset(year, month):
            namespace = command_functions("strip", "xp_reset", namespace={
                "Neighbor": Neighbor,
                "datetime": NS(datetime=NS(now=lambda: datetime(year, month, 2))),
                "FF": NS(guild=FF, bot_channel=123),
                "asyncio": NS(sleep=AsyncMock()),
            })
            await namespace["xp_reset"](client)

        with patch.object(counting_scores, "monthly_rewards", new=AsyncMock()):
            await reset(2027, 2)
            Neighbor(21, FF).set_XP(0)
            await reset(2027, 3)
            guild.fetch_member.assert_not_awaited()
            await reset(2027, 4)
            self.assertEqual({n.ID for n in Neighbor.read_all_neighbors()}, {21})
            self.assertTrue(cleanup._load_state()["initial_cleanup_done"])
            # May qualifies another departed account, but there is no second
            # ordinary-month cleanup. Missing the subsequent months must
            # break the streak even when the next run is January.
            await reset(2027, 5)
            self.assertEqual({n.ID for n in Neighbor.read_all_neighbors()}, {21})
            await reset(2027, 11)
            await reset(2027, 12)
            self.assertEqual({n.ID for n in Neighbor.read_all_neighbors()}, {21})
            await reset(2028, 1)
            self.assertEqual(Neighbor.read_all_neighbors(), [])
            self.assertEqual(cleanup._load_state()["last_cleanup_month"], 2028 * 12)

    async def test_annual_uses_pre_reset_level_not_post_ultra_zero(self):
        self.save(record(11, 0), record(21, 0))
        guild = self.roster(present=(11, 21))
        for month in range(2, 13):
            state = self.observe(month)
            await cleanup.prune_if_due(guild, state, datetime(2027, month, 2))
        Neighbor(21, FF).set_XP(1000)
        state = self.observe(1, year=2028)
        self.assertNotIn("21", state["streaks"])
        Neighbor(21, FF).set_XP(0)
        self.assertEqual(await cleanup.prune_if_due(self.roster(), state, datetime(2028, 1, 2)), [11])
        self.assertEqual({n.ID for n in Neighbor.read_all_neighbors()}, {21})
        self.assertEqual(await cleanup.prune_if_due(self.roster(), state, datetime(2028, 1, 2)), [])
