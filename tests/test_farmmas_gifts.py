import ast
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import random
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock

import discord

from commands import farmmas_gifts as gifts


class RulesTests(unittest.TestCase):
    def test_cap_exact_thresholds_and_unlimited_after_four_wins(self):
        entrants=list(range(20))
        cases=[([0]*20,1),([1]*15+[0]*5,1),([1]*16+[0]*4,2),
               ([2]*12+[1]*4+[0]*4,3),([3]*8+[2]*4+[1]*4+[0]*4,4),
               ([4]*4+[3]*4+[2]*4+[1]*4+[0]*4,None)]
        for counts,want in cases:
            self.assertEqual(gifts.cap_for(entrants,dict(zip(entrants,counts))),want)
        self.assertEqual(gifts.cap_for([],{}),1)

    def test_five_unique_first_time_winners_even_with_duplicate_reactions(self):
        entrants=list(range(20))+[19]*3
        wins={uid:1 for uid in range(15)}
        self.assertEqual(set(gifts.select_winners(entrants,wins,rng=random.Random(2))),set(range(15,20)))

    def test_cap_does_not_rise_just_because_too_few_eligible_entrants(self):
        with self.assertRaisesRegex(ValueError,'five are needed'):
            gifts.select_winners(range(10),{uid:1 for uid in range(7)})

    def test_previous_wins_above_current_cap_are_excluded(self):
        entrants=list(range(20))
        wins={uid:1 for uid in range(16)}
        wins[0]=2
        for seed in range(20):
            selected=gifts.select_winners(entrants,wins,rng=random.Random(seed))
            self.assertEqual(len(set(selected)),5)
            self.assertNotIn(0,selected)

    def test_council_cannot_win_before_eighty_percent_of_non_council_neighbors_have_won(self):
        neighbors=list(range(20))
        council=list(range(100,105))
        wins={uid:1 for uid in range(15)}
        selected=gifts.select_winners(neighbors+council,wins,council=council,rng=random.Random(2))
        self.assertEqual(set(selected),set(range(15,20)))

    def test_council_unlocked_at_eighty_percent_and_does_not_dilute_neighbor_denominator(self):
        neighbors=list(range(20))
        council=list(range(100,200))
        wins={uid:1 for uid in range(16)}
        rng=Mock()
        rng.sample.return_value=council[:5]
        self.assertEqual(gifts.select_winners(neighbors+council,wins,council=council,rng=rng),council[:5])
        self.assertEqual(set(rng.sample.call_args.args[0]),set(neighbors+council))

    def test_unlocked_council_still_obeys_same_personal_win_cap(self):
        neighbors=list(range(20))
        council=[100,101,102,103,104,105]
        wins={uid:1 for uid in range(16)}
        wins[100]=2
        rng=Mock()
        rng.sample.return_value=council[1:]
        gifts.select_winners(neighbors+council,wins,council=council,rng=rng)
        self.assertNotIn(100,rng.sample.call_args.args[0])
        self.assertIn(101,rng.sample.call_args.args[0])

    def test_council_alone_cannot_unlock_their_own_eligibility(self):
        with self.assertRaises(ValueError):
            gifts.select_winners(range(10),{uid:10 for uid in range(10)},council=range(10))

    def test_bundle_vs_items_assignments_and_private_rules_not_published(self):
        base=dict(day=9,title='Dairy',prizes=json.dumps(['Cream','Cheese','Butter','Cream','Butter']),mode='items')
        text=gifts.results(base,[1,2,3,4,5])
        self.assertIn('<@1> — Cream',text)
        self.assertIn('<@2> — Cheese',text)
        base.update(mode='bundle',prizes=json.dumps(['20 Cream','20 Butter']))
        text=gifts.results(base,[1,2,3,4,5])
        self.assertEqual(text.count('— Dairy**'),5)
        self.assertNotIn('20 Cream',text)
        self.assertNotIn('20 Butter',text)
        self.assertIn(f'<#{gifts.CLAIM_CHANNEL}>',text)
        public=gifts.announcement(base,datetime(2026,12,11,18,tzinfo=timezone.utc))+text
        for private in ['80%','60%','40%','20%','first-time','cap','Neighbor']:
            self.assertNotIn(private,public)

    def test_fixed_server_time_closing_two_calendar_days_after_post(self):
        posted=datetime(2026,12,9,18,tzinfo=timezone.utc)
        self.assertEqual(gifts.next_close(posted),datetime(2026,12,11,18,tzinfo=timezone.utc))
        late=datetime(2026,12,10,2,tzinfo=timezone.utc)  # Still December 9 ST.
        self.assertEqual(gifts.next_close(late),datetime(2026,12,11,18,tzinfo=timezone.utc))
        final=datetime(2026,12,20,18,tzinfo=timezone.utc)
        self.assertEqual(gifts.next_close(final),datetime(2026,12,22,18,tzinfo=timezone.utc))

    def test_configuration_validation_and_year_dates(self):
        now=datetime(2026,12,9,tzinfo=timezone.utc)
        self.assertEqual(gifts.parse_date('12/9',now),(2026,9))
        self.assertEqual(gifts.parse_date('12/20/2027',now),(2027,20))
        for text in ['12/8','12/21','11/9','bogus','12/9/xx','2/30']:
            with self.assertRaises(ValueError): gifts.parse_date(text,now)
        gifts.validate('Dairy','items',['Cream']*5)
        gifts.validate('Dairy','bundle',['Cream','Cheese'])
        for mode,prizes in [('items',['Cream']*6),('items',['Cream']*4),('bundle',[]),('other',['Cream'])]:
            with self.assertRaises(ValueError): gifts.validate('Dairy',mode,prizes)

    def test_maximum_bundle_fits_announcements_and_results(self):
        prizes=['x'*60]*10
        gifts.validate('Dairy','bundle',prizes)
        gift=dict(day=20,title='Dairy',mode='bundle',prizes=json.dumps(prizes))
        self.assertLessEqual(len(gifts.announcement(gift,datetime(2026,12,22,tzinfo=timezone.utc))),2000)
        self.assertLessEqual(len(gifts.results(gift,list(range(5)))),2000)

    def test_registrations_use_council_access_2pm_fixed_st_and_recovery(self):
        tree=ast.parse((Path(__file__).resolve().parents[1]/'commands/commands.py').read_text())
        defs={node.name:node for node in tree.body if isinstance(node,ast.AsyncFunctionDef)}
        self.assertIn('PRIVILEGED',ast.unparse(defs['farmmasgifts'].decorator_list[0]))
        scheduled=ast.unparse(defs['daily_farmmas_gifts'].decorator_list[0])
        self.assertIn("time='18:00'",scheduled)
        self.assertIn("timezone='UTC'",scheduled)
        self.assertIn('minutes=5',ast.unparse(defs['recover_farmmas_gifts'].decorator_list[0]))
        self.assertEqual(defs['start_farmmas_giveaway'].decorator_list,[])


class Message:
    def __init__(self,mid,content,channel,now):
        self.id,self.content,self.channel=mid,content,channel
        self.author=NS(id=99,bot=True)
        self.created_at=now
        self.reactions=[]
        self.add_reaction=AsyncMock()
        self.edit=AsyncMock()


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store=gifts.Store(Path(self.tmp.name)/'gifts.sqlite3')
        self.now=datetime(2026,12,9,18,tzinfo=timezone.utc)
        self.messages=[]
        self.members={uid:NS(id=uid,bot=False,roles=[NS(id=gifts.NEIGHBOR_ROLE)]) for uid in range(1,21)}
        async def fetch_member(uid):
            if uid not in self.members:
                raise discord.NotFound(NS(status=404,reason='Not Found'),'left')
            return self.members[uid]
        self.guild=NS(id=gifts.GUILD_ID,me=NS(id=99),fetch_member=AsyncMock(side_effect=fetch_member))
        async def send(content,**kwargs):
            message=Message(100+len(self.messages),content,self.channel,self.now)
            self.messages.append(message)
            return message
        async def fetch_message(mid):
            return next(m for m in self.messages if m.id==mid)
        async def history(**kwargs):
            for message in self.messages:
                yield message
        self.channel=NS(id=gifts.CHANNEL_ID,guild=self.guild,send=AsyncMock(side_effect=send),
                        fetch_message=AsyncMock(side_effect=fetch_message),history=history)
        self.guild.fetch_channel=AsyncMock(return_value=self.channel)
        self.client=NS(get_guild=lambda uid:self.guild)

    def configure(self,day=9,mode='items',year=2026):
        self.store.configure(year,day,'Dairy',mode,['Cream']*5,123,self.now)

    def reactors(self,message,groups):
        message.reactions=[]
        for group in groups:
            async def users(*,limit,group=group):
                for uid in group:
                    yield NS(id=uid,bot=uid==99)
            message.reactions.append(NS(users=users))

    async def test_prefilled_schedule_imports_all_twelve_confirmed_days(self):
        self.store.prefill(gifts.DEFAULTS)
        self.assertEqual(self.store.gift(2026,10)['title'],'Gingerbread House')
        self.assertEqual(json.loads(self.store.gift(2026,10)['prizes']),
                         ['10 Gingerbread Cookies','50 Brown Sugar','10 Chocolate Rolls','10 Jellybeans','10 Lollipops'])
        self.assertEqual(self.store.gift(2026,10)['state'],'ready')
        for day in range(9,21):
            self.assertEqual(self.store.gift(2026,day)['state'],'ready')
        self.assertEqual(json.loads(self.store.gift(2026,9)['prizes'])[0],'Nitro Full + Exclusive Farmmas Emoji 🎁')
        grinch=json.loads(self.store.gift(2026,17)['prizes'])
        self.assertEqual(len(grinch),5)
        self.assertTrue(all('100' in prize for prize in grinch))
        self.assertEqual(grinch[3],grinch[4])
        self.assertEqual(self.store.gift(2026,18)['mode'],'bundle')

    async def test_prefill_never_overwrites_council_changes_or_published_gifts(self):
        self.store.prefill(gifts.DEFAULTS)
        self.store.configure(2026,10,'Council edit','bundle',['5 Cream'],123,self.now)
        with self.store.connect() as db:
            db.execute("UPDATE gift SET state='open',title='Already posted' WHERE year=2026 AND day=11")
        self.store.prefill(gifts.DEFAULTS)
        self.assertEqual(self.store.gift(2026,10)['title'],'Council edit')
        self.assertEqual(self.store.gift(2026,11)['title'],'Already posted')
        self.assertEqual(self.store.gift(2026,11)['state'],'open')

    async def test_council_can_resolve_a_prefilled_draft(self):
        data=json.loads(gifts.DEFAULTS.read_text())
        data['days'][0]['needs_confirmation']=['Confirm prize name.']
        draft=Path(self.tmp.name)/'draft.json'
        draft.write_text(json.dumps(data))
        self.store.prefill(draft)
        self.assertEqual(self.store.gift(2026,9)['state'],'draft')
        await gifts.tick(self.client,store=self.store,now=self.now)
        self.channel.send.assert_not_awaited()
        self.store.configure(2026,9,'Get Together','items',['Nitro']*5,123,self.now)
        self.store.prefill(gifts.DEFAULTS)
        self.assertEqual(self.store.gift(2026,9)['state'],'ready')
        self.assertIsNone(self.store.gift(2026,9)['blocked'])
        self.assertEqual(json.loads(self.store.gift(2026,9)['prizes']),['Nitro']*5)

    async def test_daily_post_is_once_uses_farmmas_logo_and_ends_on_correct_day(self):
        self.configure()
        await gifts.tick(self.client,store=self.store,now=self.now-timedelta(seconds=1))
        self.channel.send.assert_not_awaited()
        await gifts.tick(self.client,store=self.store,now=self.now)
        await gifts.tick(self.client,store=self.store,now=self.now+timedelta(minutes=5))
        self.channel.send.assert_awaited_once()
        self.messages[0].add_reaction.assert_awaited_once()
        self.assertEqual(self.messages[0].add_reaction.call_args.args[0].id,gifts.LOGO_ID)
        gift=self.store.gift(2026,9)
        self.assertEqual(gift['state'],'open')
        self.assertEqual(gift['end_at'],datetime(2026,12,11,18,tzinfo=timezone.utc).timestamp())
        self.assertTrue(self.channel.send.call_args.kwargs['allowed_mentions'].everyone)
        self.guild.fetch_channel.assert_awaited_with(gifts.CHANNEL_ID)

    async def test_any_reaction_deduplicated_only_current_neighbors_and_no_bots(self):
        self.configure()
        await gifts.tick(self.client,store=self.store,now=self.now)
        self.members[2].roles=[]
        self.members[3].bot=True
        del self.members[4]
        self.reactors(self.messages[0],[[1,2,3,4,99],[1,5,6],[5,7,8]])
        eligible=await gifts.eligible_entrants(self.guild,self.messages[0])
        self.assertEqual(eligible,[1,5,6,7,8])

    async def test_super_reactions_also_count_and_are_deduplicated(self):
        self.configure()
        await gifts.tick(self.client,store=self.store,now=self.now)
        async def users(*,limit,type=None):
            for uid in ([1,2] if type is None else [2,3,4,5]):
                yield NS(id=uid,bot=False)
        self.messages[0].reactions=[NS(users=users,burst_count=4)]
        self.assertEqual(await gifts.eligible_entrants(self.guild,self.messages[0]),[1,2,3,4,5])

    async def test_close_draw_persisted_once_and_five_unique_winners(self):
        self.configure()
        await gifts.tick(self.client,store=self.store,now=self.now)
        self.reactors(self.messages[0],[list(range(1,11)),list(range(1,11))])
        close=self.now+timedelta(days=2)
        await gifts.tick(self.client,store=self.store,now=close-timedelta(seconds=1))
        self.assertEqual(len(self.messages),1)
        await gifts.tick(self.client,store=self.store,now=close)
        winners=json.loads(self.store.gift(2026,9)['winners'])
        self.assertEqual(len(set(winners)),5)
        self.assertEqual(self.store.gift(2026,9)['state'],'closed')
        self.assertEqual(len(self.messages),2)
        await gifts.tick(self.client,store=self.store,now=close+timedelta(minutes=5))
        self.assertEqual(len(self.messages),2)
        self.assertEqual(json.loads(self.store.gift(2026,9)['winners']),winners)
        self.assertFalse(self.channel.send.call_args.kwargs['allowed_mentions'].everyone)
        self.assertEqual(set(u.id for u in self.channel.send.call_args.kwargs['allowed_mentions'].users),set(winners))

    async def test_drawing_detects_current_council_roles_and_excludes_them_before_threshold(self):
        self.configure()
        for uid in range(6,11):
            self.members[uid].roles.append(NS(id=gifts.COUNCIL_ROLE))
        await gifts.tick(self.client,store=self.store,now=self.now)
        self.reactors(self.messages[0],[list(range(1,11))])
        await gifts.tick(self.client,store=self.store,now=self.now+timedelta(days=2))
        self.assertEqual(set(json.loads(self.store.gift(2026,9)['winners'])),set(range(1,6)))

    async def test_council_role_without_neighbor_role_never_qualifies(self):
        self.configure()
        self.members[1].roles=[NS(id=gifts.COUNCIL_ROLE)]
        self.members[2].roles.append(NS(id=gifts.COUNCIL_ROLE))
        await gifts.tick(self.client,store=self.store,now=self.now)
        self.reactors(self.messages[0],[[1,2,3,4,5,6,7]])
        council=set()
        entrants=await gifts.eligible_entrants(self.guild,self.messages[0],council=council)
        self.assertNotIn(1,entrants)
        self.assertEqual(council,{2})

    async def test_lost_start_response_recovers_existing_message_and_reaction(self):
        self.configure()
        real_send=self.channel.send.side_effect
        async def uncertain(content,**kwargs):
            await real_send(content,**kwargs)
            raise OSError('response lost')
        self.channel.send.side_effect=uncertain
        with self.assertRaises(OSError): await gifts.tick(self.client,store=self.store,now=self.now)
        self.channel.send.side_effect=real_send
        await gifts.tick(self.client,store=self.store,now=self.now+timedelta(minutes=5))
        self.assertEqual(len(self.messages),1)
        self.assertEqual(self.store.gift(2026,9)['state'],'open')
        self.messages[0].add_reaction.assert_awaited_once()

    async def test_lost_results_response_recovers_without_redraw(self):
        self.configure()
        await gifts.tick(self.client,store=self.store,now=self.now)
        self.reactors(self.messages[0],[list(range(1,11))])
        real_send=self.channel.send.side_effect
        async def uncertain(content,**kwargs):
            await real_send(content,**kwargs)
            raise OSError('response lost')
        self.channel.send.side_effect=uncertain
        close=self.now+timedelta(days=2)
        with self.assertRaises(OSError): await gifts.tick(self.client,store=self.store,now=close)
        winners=self.store.gift(2026,9)['winners']
        self.channel.send.side_effect=real_send
        await gifts.tick(self.client,store=self.store,now=close+timedelta(minutes=5))
        self.assertEqual(len(self.messages),2)
        self.assertEqual(self.store.gift(2026,9)['winners'],winners)
        self.assertEqual(self.store.gift(2026,9)['state'],'closed')

    async def test_prior_days_only_and_each_new_season_has_fresh_history(self):
        self.configure()
        self.configure(day=10)
        await gifts.tick(self.client,store=self.store,now=self.now)
        self.reactors(self.messages[0],[list(range(1,11))])
        await gifts.tick(self.client,store=self.store,now=self.now+timedelta(days=2))
        first=set(json.loads(self.store.gift(2026,9)['winners']))
        self.now+=timedelta(days=1)
        await gifts.tick(self.client,store=self.store,now=self.now)
        self.reactors(self.messages[-1],[list(range(1,11))])
        await gifts.tick(self.client,store=self.store,now=self.now+timedelta(days=2))
        second=set(json.loads(self.store.gift(2026,10)['winners']))
        self.assertFalse(first & second)

    async def test_insufficient_eligible_stays_blocked_never_awards_duplicates_or_relaxes_rules(self):
        self.configure()
        await gifts.tick(self.client,store=self.store,now=self.now)
        self.reactors(self.messages[0],[[1,2,3,4]])
        close=self.now+timedelta(days=2)
        await gifts.tick(self.client,store=self.store,now=close)
        self.assertEqual(self.store.gift(2026,9)['state'],'blocked')
        self.assertIsNone(self.store.gift(2026,9)['winners'])
        self.reactors(self.messages[0],[[1,2,3,4,5]])
        await gifts.tick(self.client,store=self.store,now=close+timedelta(minutes=5))
        self.assertEqual(self.store.gift(2026,9)['state'],'blocked')
        self.assertEqual(len(self.messages),1)

    async def test_december_twentieth_gift_finishes_on_twenty_second(self):
        self.configure(day=20)
        self.now=datetime(2026,12,20,18,tzinfo=timezone.utc)
        await gifts.tick(self.client,store=self.store,now=self.now)
        self.reactors(self.messages[0],[list(range(1,6))])
        await gifts.tick(self.client,store=self.store,now=self.now+timedelta(days=2))
        self.assertEqual(self.store.gift(2026,20)['state'],'closed')

    async def test_no_unconfigured_or_out_of_season_start(self):
        await gifts.tick(self.client,store=self.store,now=self.now)
        self.configure(day=10)
        await gifts.tick(self.client,store=self.store,now=datetime(2026,12,21,18,tzinfo=timezone.utc))
        self.channel.send.assert_not_awaited()

    async def test_council_set_preview_status_and_locked_published_configuration(self):
        context=NS(guild=self.guild,author=NS(id=123),send=AsyncMock(),
                   message=NS(content='$farmmasgifts set 12/9 bundle Dairy: 20 Cream | 20 Butter'))
        await gifts.command(context,store=self.store,now=self.now-timedelta(hours=1))
        self.assertEqual(self.store.gift(2026,9)['mode'],'bundle')
        self.channel.send.assert_not_awaited()
        context.message.content='$farmmasgifts preview 12/9'
        await gifts.command(context,store=self.store,now=self.now)
        preview=context.send.call_args.args[0]
        self.assertIn('20 Cream',preview)
        self.assertIn('each receives this bundle',preview)
        self.assertNotIn('@everyone',preview)
        context.message.content='$farmmasgifts status'
        await gifts.command(context,store=self.store,now=self.now)
        self.assertIn('12/9: Dairy — ready',context.send.call_args.args[0])
        await gifts.tick(self.client,store=self.store,now=self.now)
        with self.assertRaises(ValueError): self.configure()

    async def test_saving_today_after_two_posts_immediately(self):
        context=NS(guild=self.guild,author=NS(id=123),send=AsyncMock(),
                   message=NS(content='$farmmasgifts set 12/9 items Dairy: Cream | Cream | Cheese | Cheese | Butter'))
        await gifts.command(context,store=self.store,now=self.now)
        self.assertEqual(len(self.messages),1)
        self.assertEqual(self.store.gift(2026,9)['state'],'open')
