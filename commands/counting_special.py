"""The December 4, 2026 counting-only halving and cross-country family results."""
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import secrets

import discord

from commands import counting_scores as scores

# 8 PM fixed UTC−4 server time on December 4, not 8 PM New York time.
AT = datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc)
EVENT = 'special-2026-12-04'
LEADER_HEADER = '# Counting Game Leaderboard\n**December 4, 2026 · Special counting halving**'
FAMILY_HEADER = '# Family Scoring\n-# Less points is better\n-# Top 5 score, top 7 place'


def cross_country(runners, families, *, points_tiebreak=True):
    """Seven place, five score; missing scorers receive last place, last+1, etc.

    Input order matches the individual leaderboard. Sixth and seventh runners
    displace opponents. Tied teams compare the sum of all seven placements,
    then (if enabled) total points among their placers.
    """
    teams = {family['name']: dict(name=family['name'], runners=[]) for family in families}
    field = []
    for runner in runners:
        team = teams.get(runner['family'])
        if team is not None and len(team['runners']) < 7:
            team['runners'].append(dict(runner))
            field.append(team['runners'][-1])
    for place, runner in enumerate(field, 1):
        runner['place'] = place
    last_place = max(1,len(field))
    for team in teams.values():
        team['penalties'] = list(range(last_place,last_place+max(0,5-len(team['runners']))))
        team['score'] = sum(r['place'] for r in team['runners'][:5])+sum(team['penalties'])
        roster = team['runners']
        team['total_points'] = sum(r['points'] for r in roster)
        seven_penalties = range(last_place,last_place+max(0,7-len(roster)))
        team['seven_score'] = sum(r['place'] for r in roster)+sum(seven_penalties)
        team['tie_key'] = (team['score'],team['seven_score'])
        if points_tiebreak:
            team['tie_key'] += (-team['total_points'],)
    ordered = sorted(teams.values(), key=lambda team:(*team['tie_key'],team['name']))
    previous = None
    for index, team in enumerate(ordered,1):
        team['rank'] = previous['rank'] if previous and team['tie_key']==previous['tie_key'] else index
        previous = team
    return ordered


def safe_name(name, limit=40):
    return discord.utils.escape_mentions(discord.utils.escape_markdown(' '.join(name.split())[:limit]))


def family_payload(teams):
    standings = [FAMILY_HEADER, '']
    details = []
    fields = []
    medals = ['🥇', '🥈', '🥉']
    for team in teams:
        name = safe_name(team['name'])
        rank = team['rank']
        prefix = medals[rank-1] if rank<=3 else f'{rank}.'
        standings.append(f'{prefix} {name}')
        roster = ', '.join(f"{safe_name(r['name'])} ({r['place']})"
                           for r in team['runners']) or 'None'
        penalty = (' (penalty placements: '+', '.join(map(str,team['penalties']))+')') if team['penalties'] else ''
        tiebreak = (f"\nTie-break: {team['seven_score']} across 7 placements; "
                    f"{scores.display(team['total_points'])} counting points") if sum(
                        other['score']==team['score'] for other in teams)>1 else ''
        value = f"Top 7: {roster}\nScore: {team['score']}{penalty}{tiebreak}"
        details.append(f"**{name}**\n{value}")
        fields.append(dict(name=team['name'],value=value,inline=False))
    summary, breakdown = '\n'.join(standings), '\n\n'.join(details)
    full = summary+'\n\n'+breakdown
    if len(full)<=2000:
        return dict(content=full)
    # All seven rosters remain in one separate message, even with long names.
    return dict(content=summary, embed=dict(fields=fields))


async def prepare(guild, snapshot):
    from commands.commands import clean_nick, get_family_from_user
    families = json.loads((Path(__file__).resolve().parents[1]/'lookups/families.json').read_text())
    runners = []
    for uid, points in snapshot:
        member = guild.get_member(uid)
        if member is None:
            try:
                member = await guild.fetch_member(uid)
            except discord.NotFound:
                continue
        if member.bot:
            continue
        family = get_family_from_user(member)
        runners.append(dict(id=uid, points=points, name=(await clean_nick(member,guild)) or member.name,
                            family=family['name'] if family else None))
    lines = [LEADER_HEADER, '']
    for rank, runner in enumerate(runners[:10], 1):
        lines.append(f"{rank}. **{safe_name(runner['name'])}** (<@{runner['id']}>) — "
                     f"{scores.display_with_level(runner['points'])}")
    if not runners:
        lines.append('No counting-game players recorded.')
    lines += ['', 'Scores and levels shown are before tonight’s counting-only halving. '
              'Counting levels have been reduced using the usual counting reckoning. Server XP is unchanged.',
              '', f'<@&{scores.NEIGHBORS_ROLE}>']
    return [dict(content='\n'.join(lines), users=[r['id'] for r in runners[:10]]),
            family_payload(cross_country(runners,families))]


def output_schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS counting_special_output ('
               'event TEXT NOT NULL,part INTEGER NOT NULL,payload TEXT NOT NULL,nonce TEXT NOT NULL,'
               'status TEXT NOT NULL,message_id INTEGER,PRIMARY KEY(event,part))')


async def run(client, *, store=None, now=None):
    from commands.counting_game import CountingStore, _games, CHANNEL_ID
    now = now or datetime.now(timezone.utc)
    if now<AT:
        return
    guild = client.get_guild(scores.GUILD_ID)
    if guild is None:
        return
    store = store or CountingStore()
    async with scores.monthly_lock:
        with store.connect() as db:
            output_schema(db)
            complete = db.execute("SELECT COUNT(*) FROM counting_special_output WHERE event=? AND status='sent'",(EVENT,)).fetchone()[0]
        if complete==2:
            return
        game = _games.get((CHANNEL_ID,client.user.id))
        if game is not None:
            await asyncio.wait_for(game.barrier(), timeout=60)
        # Reuse the transactional counting-only reduction. No server XP calls.
        await asyncio.to_thread(scores.roll,store,EVENT,AT)
        with store.connect() as db:
            rows = list(db.execute('SELECT part,payload,nonce,status FROM counting_special_output WHERE event=? ORDER BY part',(EVENT,)))
            snapshot = json.loads(db.execute('SELECT snapshot FROM counting_month WHERE period=?',(EVENT,)).fetchone()[0])
        if not rows:
            payloads = await prepare(guild,snapshot)
            with store.connect() as db:
                for part,payload in enumerate(payloads):
                    db.execute("INSERT INTO counting_special_output VALUES (?,?,?,?,'ready',NULL)",
                               (EVENT,part,json.dumps(payload),secrets.token_hex(12)))
            with store.connect() as db:
                rows = list(db.execute('SELECT part,payload,nonce,status FROM counting_special_output WHERE event=? ORDER BY part',(EVENT,)))
        target = await guild.fetch_channel(scores.ANNOUNCEMENTS)
        for part,serialized,nonce,status in rows:
            if status=='sent':
                continue
            payload = json.loads(serialized)
            if status=='pending':
                recovered = None
                header = LEADER_HEADER if part==0 else FAMILY_HEADER
                async for message in target.history(limit=None,after=AT,oldest_first=True):
                    if message.author.id==client.user.id and message.content.startswith(header):
                        recovered = message
                        break
                if recovered is not None:
                    with store.connect() as db:
                        db.execute("UPDATE counting_special_output SET status='sent',message_id=? WHERE event=? AND part=?",
                                   (recovered.id,EVENT,part))
                    continue
            users = payload.pop('users',[])
            if 'embed' in payload:
                payload['embed'] = discord.Embed.from_dict(payload['embed'])
            with store.connect() as db:
                db.execute("UPDATE counting_special_output SET status='pending' WHERE event=? AND part=?",(EVENT,part))
            posted = await target.send(**payload,nonce=nonce,allowed_mentions=discord.AllowedMentions(
                everyone=False,users=[discord.Object(id=uid) for uid in users],
                roles=[discord.Object(id=scores.NEIGHBORS_ROLE)] if part==0 else False,replied_user=False))
            with store.connect() as db:
                db.execute("UPDATE counting_special_output SET status='sent',message_id=? WHERE event=? AND part=?",
                           (posted.id,EVENT,part))
        with store.connect() as db:
            db.execute("UPDATE counting_month SET status='sent' WHERE period=?",(EVENT,))
