import ast
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, Mock, patch
from types import SimpleNamespace as NS

from commands.monthly_family_xp import rank_xp_families, format_standings, announce_xp_family_standings
from commands.counting_special import cross_country


class FamilyXPTests(unittest.TestCase):
    def setUp(self):
        self.families = [
            dict(name="Fox", emoji="🦊", role_id=101, honorary_role_id=201),
            dict(name="Bunny", emoji="🐰", role_id=102, honorary_role_id=202),
            dict(name="Penguin", emoji="🐧", role_id=103, honorary_role_id=203),
        ]
        self.members = {}
        self.neighbors = []
        self.guild = NS(id=123, get_member=lambda uid: self.members.get(uid))

    def add(self, uid, xp, roles=(), *, bot=False, guild=123, departed=False):
        self.neighbors.append(NS(ID=uid, XP=xp, get_family=lambda: guild))
        if not departed:
            self.members[uid] = NS(id=uid, display_name=f"Player {uid}", bot=bot,
                                   roles=[NS(id=role) for role in roles])

    def rank(self):
        return rank_xp_families(self.guild, self.neighbors, self.families)

    def test_five_score_seven_place_eighth_runner_and_nonmembers_do_not_displace(self):
        # Highest-balance ineligible profiles must never take race places.
        self.add(100, 2000, [101], bot=True)
        self.add(101, 1999, [101], guild=999)
        self.add(102, 1998, [101], departed=True)
        self.add(103, 1997)
        for i in range(1, 9):
            self.add(i, 1000-i, [101])
        for i in range(10, 17):
            self.add(i, 1000-i, [202])  # Honorary family members count.
        self.add(20, 0, [103])
        teams = self.rank()
        a,b,c = teams
        self.assertEqual([t["name"] for t in teams], ["Fox", "Bunny", "Penguin"])
        self.assertEqual([r["place"] for r in a["runners"]], list(range(1, 8)))
        self.assertEqual([r["place"] for r in b["runners"]], list(range(8, 15)))
        self.assertEqual((a["score"], b["score"]), (15, 50))
        self.assertEqual(c["runners"], [])
        self.assertEqual(c["penalties"], [14, 15, 16, 17, 18])

    def test_tied_first_five_compare_sixth_and_seventh_sum(self):
        role = {"A":101, "B":102, "C":103}
        for i,name in enumerate("CCBABAACCCBBACBAABBCA", 1):
            self.add(i, 1000-i, [role[name]])
        teams = {team["name"]:team for team in self.rank()}
        a,b = teams["Fox"],teams["Bunny"]
        self.assertEqual(a["score"],b["score"])
        self.assertLess(a["runners"][5]["place"],b["runners"][5]["place"])
        self.assertGreater(a["seven_score"],b["seven_score"])
        self.assertLess(b["rank"],a["rank"])

    def test_exact_placement_tie_has_joint_winners_not_hidden_xp_tiebreak(self):
        for i,(family,points) in enumerate(zip("AABBBBAA",[100,90,80,79,78,77,10,9]),1):
            self.add(i, points, [101 if family=="A" else 102])
        teams = self.rank()
        a,b = teams[:2]
        self.assertEqual((a["score"],a["seven_score"]), (b["score"],b["seven_score"]))
        self.assertNotEqual(a["total_points"],b["total_points"])
        self.assertEqual((a["rank"],b["rank"]),(1,1))

    def test_report_names_winner_scores_and_tiebreaks(self):
        for i,(family,points) in enumerate(zip("AABBBBAA",[100,90,80,79,78,77,10,9]),1):
            self.add(i, points, [101 if family=="A" else 102])
        text = format_standings(self.rank())
        self.assertTrue(text.startswith("# Family XP Standings"))
        self.assertIn("🥇 🦊 **Fox** — 26 (6th + 7th:", text)
        self.assertIn("🥇 🐰 **Bunny** — 26 (6th + 7th:", text)
        self.assertIn("🥉 🐧 **Penguin**", text)
        self.assertNotIn("<@", text)

    def test_no_positive_scores_do_not_announce_a_winner(self):
        self.add(1, 0, [101])
        text = format_standings(self.rank())
        self.assertNotIn("🥇",text)
        self.assertIn("No family had a positive XP score",text)

    def test_counting_special_retains_its_original_raw_points_tiebreak(self):
        runners = [dict(id=i,name=str(i),family=f,points=x)
                   for i,(f,x) in enumerate(zip("AABBBBAA",[100,90,80,79,78,77,10,9]),1)]
        teams = cross_country(runners,[dict(name="A"),dict(name="B")])
        self.assertEqual([t["name"] for t in teams],["B","A"])
        self.assertEqual([t["rank"] for t in teams],[1,2])


class MonthlyFamilyAnnouncementTests(unittest.IsolatedAsyncioTestCase):
    async def test_announcement_uses_supplied_snapshot_and_does_not_ping(self):
        member = NS(id=1, display_name="Player 1", bot=False, roles=[NS(id=1342333037509214259)])
        guild = NS(id=123, get_member=lambda uid: member if uid == 1 else None)
        channel = NS(send=AsyncMock())
        snapshot = [NS(ID=1, XP=1000, get_family=lambda:123)]
        await announce_xp_family_standings(guild,channel,snapshot)
        channel.send.assert_awaited_once()
        self.assertIn("🥇 🦊 **Fox**", channel.send.call_args.args[0])
        mentions=channel.send.call_args.kwargs["allowed_mentions"]
        self.assertFalse(mentions.everyone)
        self.assertFalse(mentions.roles)
        self.assertFalse(mentions.users)

    async def test_individual_leaderboard_can_use_same_snapshot_without_rereading(self):
        path=Path(__file__).resolve().parents[1]/"commands"/"commands.py"
        tree=ast.parse(path.read_text())
        func=next(node for node in tree.body if getattr(node,"name",None)=="leaderboard")
        func.decorator_list=[]
        neighbor=Mock()
        neighbor.read_all_neighbors.side_effect=AssertionError("Unexpected data reread")
        namespace={"Neighbor":neighbor,"Context":object}
        exec(compile(ast.Module(body=[func],type_ignores=[]),str(path),"exec"),namespace)
        members = {i:NS(id=i,display_name=f"Member {i}",bot=False) for i in range(1,12)}
        records = [NS(ID=i,XP=2000-i,get_family=lambda:123) for i in members]
        context=NS(args=[],guild=NS(id=123,get_member=members.get),send=AsyncMock())
        await namespace["leaderboard"](neighbor,context,neighbors_snapshot=records)
        context.send.assert_awaited_once()
        body=context.send.call_args.args[0]
        self.assertIn("1) **Member 1** (XP: 1999)",body)
        self.assertIn("10) **Member 10**",body)
        self.assertNotIn("Member 11",body)
        neighbor.read_all_neighbors.assert_not_called()


if __name__ == "__main__":
    unittest.main()
