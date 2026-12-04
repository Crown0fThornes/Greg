from datetime import timedelta, datetime, timezone
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

import discord

from commands import counting_scores as scores
from commands import counting_special as special
from commands.counting_game import CountingStore, CHANNEL_ID


class FamilyScoringTests(unittest.TestCase):
    def field(self, *families):
        return [dict(id=i,name=f'Player {i}',points=1000-i,family=f) for i,f in enumerate(families,1)]

    def test_seven_place_but_only_first_five_score(self):
        teams=special.cross_country(self.field(*(['A']*8+['B']*7)),[dict(name='A'),dict(name='B')])
        self.assertEqual([r['place'] for r in teams[0]['runners']],list(range(1,8)))
        self.assertEqual([r['place'] for r in teams[1]['runners']],list(range(8,15)))
        self.assertEqual([t['score'] for t in teams],[15,50])
        self.assertNotIn(8,[r['id'] for t in teams for r in t['runners']])

    def test_missing_fourth_and_fifth_are_last_place_and_last_plus_one(self):
        teams=special.cross_country(self.field('A','A','A','B','B','B','B','B'),[dict(name='A'),dict(name='B')])
        a=next(t for t in teams if t['name']=='A')
        self.assertEqual(a['penalties'],[8,9])
        self.assertEqual(a['score'],1+2+3+8+9)
        self.assertEqual([t['name'] for t in teams],['A','B'])
        text=special.family_payload(teams)['content']
        self.assertIn('Score: 23 (penalty placements: 8, 9)',text)

    def test_empty_family_receives_five_substitute_placements(self):
        teams=special.cross_country(self.field(*(['A']*7)),[dict(name='A'),dict(name='B')])
        self.assertEqual(teams[1]['penalties'],[7,8,9,10,11])
        self.assertEqual(teams[1]['score'],45)

    def test_no_family_players_and_eighth_runners_do_not_displace(self):
        teams=special.cross_country(self.field(None,*(['A']*8),'B'),[dict(name='A'),dict(name='B')])
        self.assertEqual(teams[0]['runners'][0]['place'],1)
        self.assertEqual(teams[1]['runners'][0]['place'],8)
        self.assertEqual(teams[1]['penalties'],[8,9,10,11])

    def test_five_real_scorers_need_no_penalties(self):
        team=special.cross_country(self.field(*(['A']*5)),[dict(name='A')])[0]
        self.assertEqual(team['score'],15)
        self.assertEqual(team['penalties'],[])

    def test_equal_scores_compare_sixth_and_seventh_together(self):
        teams=special.cross_country(self.field(*'CCBABAACCCBBACBAABBCA'),
                                    [dict(name=name) for name in 'ABC'])
        a=next(t for t in teams if t['name']=='A')
        b=next(t for t in teams if t['name']=='B')
        self.assertEqual(a['score'],b['score'])
        self.assertLess(a['runners'][5]['place'],b['runners'][5]['place'])
        self.assertGreater(a['seven_score'],b['seven_score'])
        self.assertLess(b['rank'],a['rank'])
        payload=special.family_payload(teams)
        self.assertIn('Tie-break:',payload['content'])

    def test_tied_seven_runner_sums_use_counting_points(self):
        runners=self.field(*'BCAABACCBCBACBABAABCC')
        # Scores remain in descending individual leaderboard order.
        points=[1000,500,490,480,470,460,450,440,430,420,410,400,390,380,370,360,350,340,330,320,310]
        for runner,score in zip(runners,points):
            runner['points']=score
        teams=special.cross_country(runners,[dict(name=name) for name in 'ABC'])
        a=next(t for t in teams if t['name']=='A')
        b=next(t for t in teams if t['name']=='B')
        self.assertEqual(a['score'],b['score'])
        self.assertEqual(a['seven_score'],b['seven_score'])
        self.assertGreater(b['total_points'],a['total_points'])
        self.assertLess(b['rank'],a['rank'])

    def test_total_counting_points_break_remaining_tie_among_top_seven_placers(self):
        runners=self.field('A','A','B','B','B','B','A','A')
        for runner,points in zip(runners,[100,90,80,79,78,77,10,9]):
            runner['points']=points
        teams=special.cross_country(runners,[dict(name='A'),dict(name='B')])
        self.assertEqual([t['score'] for t in teams],[26,26])
        self.assertEqual([t['name'] for t in teams],['B','A'])
        self.assertEqual([t['total_points'] for t in teams],[314,209])
        self.assertEqual([t['rank'] for t in teams],[1,2])

    def test_exact_tie_stays_tied_if_every_tiebreaker_is_equal(self):
        teams=special.cross_country(self.field('A','A','B','B','B','B','A','A'),
                                    [dict(name='A'),dict(name='B')])
        self.assertEqual(teams[0]['tie_key'],teams[1]['tie_key'])
        self.assertEqual([t['rank'] for t in teams],[1,1])

    def test_long_names_still_fit_one_family_message(self):
        families=[dict(name=f'Family {i}') for i in range(7)]
        runners=self.field(*[f'Family {i}' for i in range(7) for _ in range(7)])
        for runner in runners:
            runner['name']='*'*32
        payload=special.family_payload(special.cross_country(runners,families))
        self.assertLessEqual(len(payload['content']),2000)
        self.assertEqual(len(payload['embed']['fields']),7)
        embed=discord.Embed.from_dict(payload['embed'])
        self.assertLessEqual(len(embed),6000)
        self.assertTrue(all(len(field.value)<=1024 for field in embed.fields))

    def test_schedule_is_december_fourth_at_eight_pm_fixed_server_time(self):
        self.assertEqual(special.AT.astimezone(timezone(timedelta(hours=-4))).isoformat(),'2026-12-04T20:00:00-04:00')


class SpecialHalvingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store=CountingStore(Path(self.tmp.name)/'counting.sqlite3')
        self.state=dict(channel_id=CHANNEL_ID,cursor=88,value=30,last_user=5)
        for uid,points in [(1,10000),(2,-1000)]:
            self.store.save(self.state,score_event=dict(message_id=uid,user_id=uid,delta=points,
                occurred=(special.AT-timedelta(seconds=1)).timestamp(),milestone=False))
        self.sent=[]
        async def send(content,**kwargs):
            message=NS(id=900+len(self.sent),content=content,author=NS(id=99))
            self.sent.append(message)
            return message
        async def history(**kwargs):
            for message in self.sent:
                yield message
        self.target=NS(send=AsyncMock(side_effect=send),history=history)
        self.guild=NS(fetch_channel=AsyncMock(return_value=self.target))
        self.client=NS(get_guild=Mock(return_value=self.guild),user=NS(id=99))
        self.payloads=[dict(content=special.LEADER_HEADER+'\nTop 10',users=[1]),dict(content=special.FAMILY_HEADER+'\nFamilies')]
        self.real_prepare=special.prepare
        self.preparer=AsyncMock(return_value=self.payloads)
        self.patch=patch.object(special,'prepare',self.preparer)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.games=patch('commands.counting_game._games',{})
        self.games.start()
        self.addCleanup(self.games.stop)

    async def test_real_preparation_uses_clean_names_top_ten_pings_and_all_seven_families(self):
        families=json.loads((Path(__file__).resolve().parents[1]/'lookups/families.json').read_text())
        members={uid:NS(id=uid,name=f'Player {uid}',display_name=f'[B] Player {uid} 🔥',bot=False,
                        family=families[0 if uid<=8 else 1]['name']) for uid in range(1,15)}
        self.guild.get_member=lambda uid:members[uid]
        clean=AsyncMock(side_effect=lambda member,guild:member.name)
        command=NS(clean_nick=clean,get_family_from_user=lambda member:dict(name=member.family))
        with patch.dict('sys.modules',{'commands.commands':command}):
            payloads=await self.real_prepare(self.guild,[[uid,20000-uid] for uid in members])
        self.assertEqual(payloads[0]['users'],list(range(1,11)))
        self.assertIn('**Player 1** (<@1>) — 19,999 (Lvl:',payloads[0]['content'])
        self.assertNotIn('[B]',payloads[0]['content'])
        self.assertNotIn('<@11>',payloads[0]['content'])
        self.assertEqual(clean.await_count,14)
        family_text=payloads[1]['content']+json.dumps(payloads[1].get('embed',{}))
        for family in families:
            self.assertIn(family['name'],family_text)
        self.assertIn('penalty placements',family_text)

    async def test_never_runs_early(self):
        await special.run(self.client,store=self.store,now=special.AT-timedelta(seconds=1))
        self.client.get_guild.assert_not_called()
        self.assertEqual(scores.score(self.store,1),10000)

    async def test_one_halving_two_messages_before_halving_snapshot_and_no_game_reset(self):
        await special.run(self.client,store=self.store,now=special.AT)
        await special.run(self.client,store=self.store,now=special.AT+timedelta(hours=1))
        self.assertEqual(self.target.send.await_count,2)
        self.assertEqual(scores.score(self.store,1),scores.reckoning_score(10000))
        self.assertEqual(scores.score(self.store,2),scores.reckoning_score(-1000))
        self.assertEqual(self.store.load(CHANNEL_ID),self.state)
        self.assertEqual(self.preparer.call_args.args[1],[[1,10000],[2,-1000]])
        self.assertEqual([m.content for m in self.sent],[p['content'] for p in self.payloads])
        self.guild.fetch_channel.assert_awaited_once_with(scores.ANNOUNCEMENTS)

    async def test_after_cutoff_points_keep_full_value(self):
        self.store.save(self.state,score_event=dict(message_id=3,user_id=1,delta=100,
            occurred=(special.AT+timedelta(seconds=1)).timestamp(),milestone=False))
        await special.run(self.client,store=self.store,now=special.AT+timedelta(seconds=2))
        self.assertEqual(scores.score(self.store,1),scores.reckoning_score(10000)+100)

    async def test_connection_lost_after_first_post_recovers_without_duplicate_or_rehalving(self):
        real_send=self.target.send.side_effect
        async def uncertain(content,**kwargs):
            await real_send(content,**kwargs)
            raise OSError('accepted but response lost')
        self.target.send.side_effect=uncertain
        with self.assertRaises(OSError):
            await special.run(self.client,store=self.store,now=special.AT)
        self.target.send.side_effect=real_send
        await special.run(self.client,store=self.store,now=special.AT+timedelta(minutes=5))
        self.assertEqual(len(self.sent),2)
        self.assertEqual(scores.score(self.store,1),scores.reckoning_score(10000))
        self.preparer.assert_awaited_once()

    async def test_late_offline_event_replays_through_special_cutoff_once(self):
        await special.run(self.client,store=self.store,now=special.AT)
        self.store.save(self.state,score_event=dict(message_id=3,user_id=1,delta=100,
            occurred=(special.AT-timedelta(seconds=2)).timestamp(),milestone=False))
        self.assertEqual(scores.score(self.store,1),scores.reckoning_score(10100))

    async def test_monthly_worker_does_not_publish_special_as_monthly_report(self):
        scores.roll(self.store,special.EVENT,special.AT)
        self.guild.get_member=lambda uid:NS(display_name='Player',bot=False)
        command=NS(clean_nick=AsyncMock(return_value='Player'))
        with patch.dict('sys.modules',{'commands.commands':command}):
            await scores.monthly_rewards(self.client,store=self.store,now=datetime(2027,1,2,23,tzinfo=timezone.utc))
        self.assertEqual(self.target.send.await_count,1)
        self.assertIn('December 2026',self.sent[0].content)
