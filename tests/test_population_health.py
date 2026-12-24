from datetime import datetime, timezone
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from command_handler import AccessType, Command, Scheduled
from commands import population_health_report as report
from commands.neighborhood_space import BY_ALIAS, HEALTH_NEIGHBORHOODS, collect_space
from population_health import Population, community_tier, format_review, post_population_review


class PopulationTests(unittest.TestCase):
    def test_neighborhood_specific_boundaries(self):
        for name, target in (("Pro",29), ("Main",29), ("Junior",30), ("Garden",30), ("Carnival",25)):
            for members, waitlisted, tier in [
                (target-7, 1, "Critical"), (target-6, 1, "Unhealthy"), (target-5, 0, "Unhealthy"),
                (target-3, 0, "Unhealthy"), (target-3, 3, "Normal"), (target-2, 0, "Normal"),
                (target-1, 7, "Thriving"), (target, 0, "Normal"),
                (target, 1, "Healthy"), (target, 3, "Healthy"), (target, 4, "Thriving"),
                (target, 6, "Thriving"), (target, 7, "High Demand*"),
            ]:
                with self.subTest(name=name, members=members, waitlisted=waitlisted):
                    row = Population(name, members, waitlisted)
                    self.assertEqual(row.target, target)
                    self.assertEqual(row.tier[1], tier)

    def test_members_and_waitlist_count_equally_toward_the_tier(self):
        self.assertEqual(Population("Carnival", 30, 0).tier[1], "Thriving")
        self.assertEqual(Population("Carnival", 25, 5).tier[1], "Thriving")
        self.assertEqual(Population("Carnival", 30, 2).tier[1], "High Demand*")
        self.assertEqual(Population("Pro", 30, 4).tier[1], "Thriving")

    def test_bad_counts(self):
        for members, waitlisted in [(31,0),(-1,0),(30,-1),(None,0),(30,None),(True,0)]:
            with self.assertRaises(ValueError):
                Population("Pro", members, waitlisted)

    def test_report_is_exactly_one_line_per_neighborhood_and_has_no_footer(self):
        rows = [Population("Pro",22,0), Population("Main",29,3), Population("Junior",30,5),
                Population("Garden",28,0), Population("Carnival",25,7)]
        self.assertEqual(format_review(rows, logos={"Pro": "<:ffp_logo:123>", "Main": "<:ff_logo:124>"}), "\n".join([
            "# Population Health Status Report",
            "<:ffp_logo:123> **Pro:** 🔴 Critical (22/29 members)",
            "<:ff_logo:124> **Main:** 🟢 Healthy (29/29 members + 3 waitlisted)",
            "**Junior:** 🟣 Thriving (30/30 members + 5 waitlisted)",
            "**Garden:** 🟡 Normal (28/30 members)",
            "**Carnival:** 🟣 High Demand* (25/25 members + 7 waitlisted)",
            "",
            "**Overall FF Status:** 🟢 Healthy",
        ]))

    def test_community_applies_scaled_cutoffs_to_combined_population(self):
        fixed = [Population("Pro", 29, 0), Population("Main", 29, 0),
                 Population("Junior", 30, 0), Population("Garden", 25, 0)]
        for members, waitlisted, tier in [
            (0, 0, "Critical"), (1, 0, "Unhealthy"),
            (15, 0, "Unhealthy"), (15, 1, "Normal"),
            (30, 0, "Normal"), (30, 1, "Healthy"),
            (30, 15, "Healthy"), (30, 16, "Thriving"),
            (30, 30, "Thriving"), (30, 31, "High Demand*"),
        ]:
            with self.subTest(members=members, waitlisted=waitlisted):
                rows = fixed + [Population("Carnival", members, waitlisted)]
                self.assertEqual(community_tier(rows)[1], tier)
        with self.assertRaisesRegex(ValueError, "all five"):
            community_tier(fixed)

    def test_live_snapshot_has_normal_overall_status_without_numbers(self):
        rows = [Population("Pro", 27, 0), Population("Main", 30, 0),
                Population("Junior", 28, 1), Population("Garden", 28, 0),
                Population("Carnival", 17, 0)]
        self.assertEqual(format_review(rows).splitlines()[-1], "**Overall FF Status:** 🟡 Normal")

    def test_invalid_snapshot(self):
        with self.assertRaises(ValueError):
            format_review([])
        with self.assertRaises(ValueError):
            format_review([Population("Pro",30,0), Population("pro",30,0)])


class PostingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.channel = NS(send=AsyncMock(), permissions_for=lambda _: NS(view_channel=False))
        self.guild = NS(id=report.FF.guild, default_role=object(), fetch_channel=AsyncMock(return_value=self.channel))
        self.client = NS(get_guild=Mock(return_value=self.guild))

    async def test_source_failure_is_not_posted(self):
        get = AsyncMock(side_effect=RuntimeError("source unavailable"))
        send = AsyncMock()
        with self.assertRaises(RuntimeError):
            await post_population_review(get, send)
        send.assert_not_awaited()

    async def test_automatic_never_posts_or_reads_discord_during_recess(self):
        with patch.object(report, "live_population", new=AsyncMock()) as source:
            for date in [(2026,12,27), (2027,1,3), (2027,4,4), (2027,7,4), (2027,10,3)]:
                await report.post_weekly(self.client, now=datetime(*date,22,tzinfo=timezone.utc))
        source.assert_not_awaited()
        self.client.get_guild.assert_not_called()
        self.channel.send.assert_not_awaited()

    async def test_sunday_reviews_and_manual_on_demand_attach_the_legend_to_the_report(self):
        uploads = []

        async def capture_attachment(message, *, file, allowed_mentions):
            uploads.append((file.filename, file.fp.read()))

        self.channel.send.side_effect = capture_attachment
        self.assertIn("health", Command.available_commands)
        self.assertEqual(Scheduled.available_commands["weekly_population_health"].day_of_week, 6)
        self.assertEqual(str(Scheduled.available_commands["weekly_population_health"].time), "18:00:00")
        logos = {"Pro": "<:farmmas_ffp_logo:1170071905089368075>"}
        with patch.object(report, "live_population", new=AsyncMock(return_value=[Population("Pro",29,2)])), \
             patch.object(report, "report_logos", return_value=logos), \
             patch.object(report, "in_recess", return_value=True):
            await report.health(None, NS(guild=self.guild, channel=self.channel, args=[], access_type=AccessType.PRIVILEGED))
        with patch.object(report, "live_population", new=AsyncMock(return_value=[Population("Pro",29,2)])), \
             patch.object(report, "report_logos", return_value=logos):
            await report.post_weekly(self.client, now=datetime(2027,1,17,22,tzinfo=timezone.utc))
        self.assertEqual(self.channel.send.await_count, 2)
        legend_bytes = report.LEGEND_PATH.read_bytes()
        self.assertTrue(legend_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(uploads, [("population-health-legend.png", legend_bytes)] * 2)
        self.assertTrue(all(call.kwargs["file"].fp.closed for call in self.channel.send.await_args_list))
        self.assertEqual(self.channel.send.await_args_list[0].args, self.channel.send.await_args_list[1].args)
        self.assertIn("<:farmmas_ffp_logo:1170071905089368075> **Pro:** 🟢 Healthy (29/29 members + 2 waitlisted)",
                      self.channel.send.await_args.args[0])
        self.assertEqual(self.channel.send.await_args.kwargs["allowed_mentions"].to_dict(), {"parse":[]})
        self.guild.fetch_channel.assert_awaited_once_with(report.FF.leaders_bot_channel)

    async def test_shared_space_counts_all_roles_and_waitlist_headers(self):
        pro, junior = BY_ALIAS["pro"], BY_ALIAS["junior"]
        self.assertIs(junior, BY_ALIAS["ffj"])
        members = [NS(roles=[NS(id=pro.role_id), NS(id=junior.role_id)]), NS(roles=[NS(id=pro.role_id)])]
        async def fetch_members(*, limit):
            self.assertIsNone(limit)
            for person in members:
                yield person
        def waitlist(cid):
            async def history(*, limit):
                self.assertIsNone(limit)
                for _ in range(3 if cid == pro.waitlist_id else 0):
                    yield object()
            return NS(history=history)
        guild = NS(get_role=lambda rid: NS(id=rid), fetch_members=fetch_members,
                   fetch_channel=AsyncMock(side_effect=waitlist))
        self.assertEqual(await collect_space(guild, [pro, junior]), [(pro,2,2), (junior,2,0)])
        self.assertEqual([x.name for x in HEALTH_NEIGHBORHOODS], ["Pro", "Main", "Junior", "Garden", "Carnival"])
        guild.get_role = lambda _: None
        with self.assertRaisesRegex(ValueError, "Pro membership role"):
            await collect_space(guild, [pro])
