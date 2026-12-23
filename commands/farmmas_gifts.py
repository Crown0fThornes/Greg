"""Council-configured Farmmas gifts, durable posting and private fair drawings."""
import asyncio
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import json
import logging
from pathlib import Path
import random
import re
import secrets
import sqlite3

import discord

GUILD_ID = 647883751853916162
CHANNEL_ID = 784803565151453214
NEIGHBOR_ROLE = 1181330910747054211
COUNCIL_ROLE = 648188387836166168
LOGO_ID = 1170071779037945907
CLAIM_CHANNEL = 1033207181857800242
TRACK_CATEGORY = 648227515885682710
TRACK_CHANNEL = 'farmmas-gift-distribution'
TRACK_REACTIONS = ('1️⃣', '2️⃣', '3️⃣', '4️⃣', '5️⃣')
ST = timezone(timedelta(hours=-4))
PATH = Path(__file__).resolve().parents[1]/'data/farmmas_gifts.sqlite3'
DEFAULTS = Path(__file__).resolve().parents[1]/'lookups/farmmas_gifts_2026.json'
lock = asyncio.Lock()
log = logging.getLogger(__name__)
HELP = '''**Farmmas gifts — Council controls**
`$farmmasgifts set 12/9 items Dairy: 100 Cream | 100 Cream | 100 Cheese | 100 Cheese | 100 Butter`
Items: list exactly five prizes; each winner gets one. Repeats are fine.
`$farmmasgifts set 12/10 bundle Dairy bundle: 20 Cream | 20 Cheese | 20 Butter`
Bundle: every one of the five winners receives everything listed. Quantities are **per winner**.
`$farmmasgifts preview 12/9` — see the public announcement without posting it.
`$farmmasgifts status` — see all 12 days and any draw needing attention.
`$farmmasgifts track` — create or refresh the Council distribution tracker.
Use `12/9/2026` to specify a year. Gifts can be changed until posted.
Posts start at 2 PM ST; draws close at 2 PM ST two days after posting.
Saving today's gift after 2 PM starts it immediately. Unconfigured days never post placeholders.'''


class Store:
    def __init__(self, path=PATH, *, defaults=None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE IF NOT EXISTS gift ('
                'year INTEGER NOT NULL,day INTEGER NOT NULL,title TEXT NOT NULL,mode TEXT NOT NULL,'
                'prizes TEXT NOT NULL,author INTEGER NOT NULL,updated REAL NOT NULL,'
                "state TEXT NOT NULL DEFAULT 'ready',start_id INTEGER,end_at REAL,winners TEXT,"
                'blocked TEXT,entrants TEXT,PRIMARY KEY(year,day))')
            if 'entrants' not in {row['name'] for row in db.execute('PRAGMA table_info(gift)')}:
                db.execute('ALTER TABLE gift ADD COLUMN entrants TEXT')
            db.execute('CREATE TABLE IF NOT EXISTS output ('
                'year INTEGER NOT NULL,day INTEGER NOT NULL,kind TEXT NOT NULL,content TEXT NOT NULL,'
                "nonce TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'ready',message_id INTEGER,"
                'PRIMARY KEY(year,day,kind))')
        if defaults is not None or self.path.resolve()==PATH.resolve():
            self.prefill(DEFAULTS if defaults is None else defaults)

    def prefill(self, path):
        """Seed the supplied schedule; preserve Council edits and live gifts."""
        data = json.loads(Path(path).read_text())
        year = data['year']
        prepared = []
        for entry in data['days']:
            day = entry['day']
            if not 9<=day<=20:
                raise ValueError('Prefilled Farmmas days must be December 9–20.')
            questions = entry.get('needs_confirmation',[])
            if not questions:
                validate(entry['title'],entry['mode'],entry['prizes'])
            prepared.append((year,day,entry['title'],entry['mode'],json.dumps(entry['prizes']),
                             datetime.now(timezone.utc).timestamp(),'draft' if questions else 'ready',
                             ' '.join(questions) or None))
        with self.connect() as db:
            for values in prepared:
                db.execute('INSERT INTO gift(year,day,title,mode,prizes,author,updated,state,blocked) '
                           'VALUES (?,?,?,?,?,0,?,?,?) ON CONFLICT(year,day) DO UPDATE SET '
                           'title=excluded.title,mode=excluded.mode,prizes=excluded.prizes,'
                           'updated=excluded.updated,state=excluded.state,blocked=excluded.blocked '
                           "WHERE gift.state='draft' AND gift.author=0",values)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def gift(self, year, day):
        with self.connect() as db:
            row = db.execute('SELECT * FROM gift WHERE year=? AND day=?',(year,day)).fetchone()
        return dict(row) if row else None

    def configure(self, year, day, title, mode, prizes, author, now):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT state FROM gift WHERE year=? AND day=?',(year,day)).fetchone()
            if existing and existing['state'] not in ('ready','draft'):
                raise ValueError('That gift has already started; its prizes cannot be changed.')
            db.execute('INSERT INTO gift (year,day,title,mode,prizes,author,updated) VALUES (?,?,?,?,?,?,?) '
                'ON CONFLICT(year,day) DO UPDATE SET title=excluded.title,mode=excluded.mode,'
                "prizes=excluded.prizes,author=excluded.author,updated=excluded.updated,state='ready',blocked=NULL",
                (year,day,title,mode,json.dumps(prizes),author,now.timestamp()))


def parse_date(value, now):
    parts = value.split('/')
    if len(parts) not in (2,3):
        raise ValueError('Use a Farmmas date such as 12/9 or 12/9/2026.')
    try:
        month, day = map(int,parts[:2])
        year = int(parts[2]) if len(parts)==3 else now.astimezone(ST).year
        result = date(year,month,day)
    except (ValueError,OverflowError):
        raise ValueError('Use a valid Farmmas date such as 12/9/2026.') from None
    if result.month!=12 or not 9<=result.day<=20:
        raise ValueError('Farmmas gift dates run from December 9 through December 20.')
    return result.year,result.day


def ordinal(number):
    return str(number)+('th' if 10<=number%100<=20 else {1:'st',2:'nd',3:'rd'}.get(number%10,'th'))


def next_close(now):
    local = now.astimezone(ST)
    return (local+timedelta(days=2)).replace(hour=14,minute=0,second=0,microsecond=0)


def plain(value):
    return discord.utils.escape_mentions(discord.utils.escape_markdown(value))


def announcement(gift, end):
    prizes = json.loads(gift['prizes'])
    number = gift['day']-8
    lines = [f"# 🎁 Day {number} — {plain(gift['title'])} ❄️",'',
             f'On the {ordinal(number)} of Farmmas the Council gave to me…','']
    if gift['mode']=='bundle':
        lines += ['**Five winners — each receives this bundle:**']
        lines += ['> '+plain(prize) for prize in prizes]
    else:
        lines += [f'> Gift {index}. {plain(prize)}' for index,prize in enumerate(prizes,1)]
    lines += ['', 'React to this message to enter! Five winners will be chosen at random.',
              f'Ends <t:{int(end.timestamp())}:F> (<t:{int(end.timestamp())}:R>).','', '@everyone']
    return '\n'.join(lines)


def validate(title, mode, prizes):
    if mode not in ('items','bundle'):
        raise ValueError('Choose `items` (five individual prizes) or `bundle` (everything listed for each winner).')
    if not title or len(title)>100 or '\n' in title:
        raise ValueError('Use a single-line gift title of 1–100 characters.')
    if not prizes or any(not p or len(p)>150 or '\n' in p for p in prizes):
        raise ValueError('Separate nonempty, single-line gifts with |; each gift can be up to 150 characters.')
    if mode=='items' and len(prizes)!=5:
        raise ValueError('An items day needs exactly five prizes, including repeats if appropriate.')
    if mode=='bundle' and len(prizes)>10:
        raise ValueError('A bundle can contain up to ten things; amounts are per winner.')
    dummy=dict(title=title,day=20,mode=mode,prizes=json.dumps(prizes))
    if len(announcement(dummy,datetime(2026,12,22,18,tzinfo=timezone.utc)))>1900:
        raise ValueError('That announcement is too long; shorten the title or gift descriptions.')


def cap_for(entrants, wins):
    if not entrants:
        return 1
    cap = 1
    for previous,percent in ((1,80),(2,60),(3,40),(4,20)):
        if sum(wins.get(uid,0)>=previous for uid in entrants)*100 < len(entrants)*percent:
            return cap
        if previous==4:
            return None
        cap += 1
    return cap


def select_winners(entrants, wins, *, council=(), rng=None):
    entrants = sorted(set(entrants))
    council = set(council)
    neighbors = [uid for uid in entrants if uid not in council]
    # Council participation cannot dilute the Neighbor thresholds or unlock
    # eligibility by itself. Council still needs the Neighbor role to enter.
    unlocked = bool(neighbors) and sum(wins.get(uid,0)>=1 for uid in neighbors)*100>=len(neighbors)*80
    cap = cap_for(neighbors,wins)
    eligible = [uid for uid in entrants if (uid not in council or unlocked)
                and (cap is None or wins.get(uid,0)<cap)]
    if len(eligible)<5:
        raise ValueError(f'Only {len(eligible)} eligible unique entrants under the current eligibility rules; five are needed.')
    return (rng or random.SystemRandom()).sample(eligible,5)


async def eligible_entrants(guild, message, *, council=None):
    users = {}
    for reaction in message.reactions:
        async for user in reaction.users(limit=None):
            if not user.bot:
                users[user.id] = user
        if getattr(reaction,'burst_count',0):
            async for user in reaction.users(limit=None,type=discord.ReactionType.burst):
                if not user.bot:
                    users[user.id] = user
    return await eligible_members(guild,users,council=council)


async def eligible_members(guild, users, *, council=None):
    eligible = []
    for uid in sorted(users):
        try:
            member = await guild.fetch_member(uid)
        except discord.NotFound:
            continue
        if not member.bot and any(role.id==NEIGHBOR_ROLE for role in member.roles):
            eligible.append(uid)
            if council is not None and any(role.id==COUNCIL_ROLE for role in member.roles):
                council.add(uid)
    return eligible


def results(gift, winners):
    number = gift['day']-8
    prizes = json.loads(gift['prizes'])
    lines = [f"# 🎁 Winners: Day {number} — {plain(gift['title'])} ❄️",'',
             f'Open a Council ticket to collect your gift: <#{CLAIM_CHANNEL}>',
             'Select **Farmmas Prize collection**.','']
    for index,uid in enumerate(winners):
        prize = gift['title'] if gift['mode']=='bundle' else prizes[index]
        lines.append(f'> Gift {index+1}. **<@{uid}> — {plain(prize)}** 🎉')
    lines += ['', 'Congrats, and happy Farmmas!']
    return '\n'.join(lines)


async def send_once(store, channel, year, day, kind, content, now, *, users=()):
    with store.connect() as db:
        db.execute('INSERT OR IGNORE INTO output(year,day,kind,content,nonce) VALUES (?,?,?,?,?)',
                   (year,day,kind,content,secrets.token_hex(12)))
        row = dict(db.execute('SELECT * FROM output WHERE year=? AND day=? AND kind=?',(year,day,kind)).fetchone())
    if row['status']=='sent':
        return await channel.fetch_message(row['message_id'])
    if row['status']=='pending':
        after = datetime(year,12,day,0,tzinfo=ST)
        async for message in channel.history(limit=None,after=after,oldest_first=True):
            if message.author.id==channel.guild.me.id and message.content==row['content']:
                with store.connect() as db:
                    db.execute("UPDATE output SET status='sent',message_id=? WHERE year=? AND day=? AND kind=?",
                               (message.id,year,day,kind))
                return message
    with store.connect() as db:
        db.execute("UPDATE output SET status='pending' WHERE year=? AND day=? AND kind=?",(year,day,kind))
    message = await channel.send(row['content'],nonce=row['nonce'],allowed_mentions=discord.AllowedMentions(
        everyone=kind=='start',roles=False,users=[discord.Object(id=uid) for uid in users],replied_user=False))
    with store.connect() as db:
        db.execute("UPDATE output SET status='sent',message_id=? WHERE year=? AND day=? AND kind=?",
                   (message.id,year,day,kind))
    return message


async def start(store, channel, gift, now):
    year,day = gift['year'],gift['day']
    end = next_close(now)
    with store.connect() as db:
        db.execute("UPDATE gift SET state='starting',end_at=COALESCE(end_at,?) WHERE year=? AND day=?",(end.timestamp(),year,day))
    gift = store.gift(year,day)
    end = datetime.fromtimestamp(gift['end_at'],timezone.utc)
    message = await send_once(store,channel,year,day,'start',announcement(gift,end),now)
    # The message's actual posting date is authoritative, including a recovered
    # successful send whose response was lost across midnight.
    actual_end = next_close(message.created_at)
    if actual_end.timestamp()!=gift['end_at']:
        with store.connect() as db:
            db.execute('UPDATE gift SET end_at=? WHERE year=? AND day=?',(actual_end.timestamp(),year,day))
        await message.edit(content=announcement(gift,actual_end),allowed_mentions=discord.AllowedMentions.none())
    await message.add_reaction(discord.PartialEmoji(name='farmmas_ff_logo',id=LOGO_ID))
    with store.connect() as db:
        db.execute("UPDATE gift SET state='open',start_id=? WHERE year=? AND day=?",(message.id,year,day))


async def close(store, channel, gift, now):
    year,day = gift['year'],gift['day']
    if gift['winners'] is None:
        council = set()
        if gift['entrants'] is None:
            message = await channel.fetch_message(gift['start_id'])
            entrants = await eligible_entrants(channel.guild,message,council=council)
            with store.connect() as db:
                db.execute('UPDATE gift SET entrants=? WHERE year=? AND day=?',(json.dumps(entrants),year,day))
        else:
            entrants = await eligible_members(channel.guild,json.loads(gift['entrants']),council=council)
        counts = Counter()
        with store.connect() as db:
            for row in db.execute('SELECT winners FROM gift WHERE year=? AND day<? AND winners IS NOT NULL',(year,day)):
                counts.update(json.loads(row['winners']))
        try:
            winners = select_winners(entrants,counts,council=council)
        except ValueError as error:
            with store.connect() as db:
                db.execute("UPDATE gift SET state='blocked',blocked=? WHERE year=? AND day=?",(str(error),year,day))
            if gift['blocked']!=str(error):
                log.warning('Farmmas draw for %s-12-%s is waiting: %s',year,day,error)
            return
        # Persist the draw before sending anything. A retry must not redraw.
        with store.connect() as db:
            db.execute("UPDATE gift SET state='drawing',winners=?,blocked=NULL WHERE year=? AND day=?",
                       (json.dumps(winners),year,day))
    else:
        winners = json.loads(gift['winners'])
    gift = store.gift(year,day)
    content = results(gift,winners)
    await send_once(store,channel,year,day,'result',content,now,users=winners)
    with store.connect() as db:
        db.execute("UPDATE gift SET state='closed' WHERE year=? AND day=?",(year,day))


async def tick(client=None, *, guild=None, store=None, now=None):
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(ST)
    guild = guild or client.get_guild(GUILD_ID)
    if guild is None:
        return
    store = store or Store()
    async with lock:
        with store.connect() as db:
            pending = [dict(row) for row in db.execute("SELECT * FROM gift WHERE state IN ('starting','open','drawing','blocked') ORDER BY year,day")]
        today = store.gift(local.year,local.day) if local.month==12 and 9<=local.day<=20 and local.hour>=14 else None
        if not pending and (not today or today['state']!='ready'):
            return
        channel = await guild.fetch_channel(CHANNEL_ID)
        for gift in pending:
            try:
                if gift['state']=='starting':
                    await start(store,channel,gift,now)
                    gift = store.gift(gift['year'],gift['day'])
                if gift['state']=='drawing' or (gift['end_at'] is not None and gift['end_at']<=now.timestamp()):
                    await close(store,channel,gift,now)
            except discord.HTTPException:
                # Do not let one missing message prevent other days from running.
                log.exception('Farmmas gift %s-12-%s needs retry',gift['year'],gift['day'])
        if today and today['state']=='ready':
            await start(store,channel,today,now)


def tracking_post(gift):
    prizes = json.loads(gift['prizes'])
    winners = json.loads(gift['winners']) if gift['winners'] else []
    lines = [f"# Farmmas Day {gift['day']-8}: {plain(gift['title'])}"]
    bundle = gift['mode']=='bundle'
    if bundle:
        lines.append("Each of the five winners gets this bundle:")
        lines.extend(f"> {plain(prize)}" for prize in prizes)
    for index, emoji in enumerate(TRACK_REACTIONS):
        prize = "Full bundle" if bundle else plain(prizes[index])
        winner = f" · <@{winners[index]}>" if index < len(winners) else ""
        lines.append(f"{emoji} {prize}{winner}")
    lines.extend(("", "React with the gift number **after** you hand it over. "
                  "Greg's starter reactions don't count."))
    return "\n".join(lines)


async def sync_tracking(guild, store, year):
    category = await guild.fetch_channel(TRACK_CATEGORY)
    if not isinstance(category, discord.CategoryChannel) or category.guild.id != GUILD_ID:
        raise ValueError('The requested Council category was not found in FF.')
    if category.permissions_for(guild.default_role).view_channel:
        raise ValueError('The requested category is visible to @everyone; no tracker was created.')
    # The all-channel REST fetch can fail on newer Discord channel types.
    # Use the category's cached text channels; discord.py also caches creations immediately.
    channels = [ch for ch in category.text_channels if ch.name == TRACK_CHANNEL]
    if len(channels)>1:
        raise ValueError('There are duplicate tracker channels; keep one before retrying.')
    channel = channels[0] if channels else await guild.create_text_channel(
        TRACK_CHANNEL, category=category, reason='Council Farmmas gift distribution tracker')
    if channel.permissions_for(guild.default_role).view_channel:
        raise ValueError('The existing tracker is visible to @everyone; no tracker posts were added.')
    with store.connect() as db:
        days = [dict(row) for row in db.execute(
            'SELECT * FROM gift WHERE year=? AND start_id IS NOT NULL ORDER BY day',(year,))]
    # Reuse the same bot posts and keep Council reactions when updating winners.
    prefix = f'-# Farmmas tracker · {year}-12-'
    posts = {}
    async for message in channel.history(limit=None):
        if message.author.id==guild.me.id and message.content.splitlines():
            marker = message.content.splitlines()[-1]
            if marker.startswith(prefix):
                posts[marker] = message
    for gift in days:
        marker = f"{prefix}{gift['day']:02d}"
        content = f"{tracking_post(gift)}\n{marker}"
        message = posts.get(marker)
        if message is None:
            message = await channel.send(content,allowed_mentions=discord.AllowedMentions.none())
        elif message.content!=content:
            await message.edit(content=content,allowed_mentions=discord.AllowedMentions.none())
        seeded = {str(reaction.emoji) for reaction in message.reactions if reaction.me}
        for emoji in TRACK_REACTIONS:
            if emoji not in seeded:
                await message.add_reaction(emoji)
    return channel, len(days)


async def command(context, *, store=None, now=None):
    if context.guild is None or context.guild.id!=GUILD_ID:
        raise ValueError('Use this command in the FF server.')
    now = now or datetime.now(timezone.utc)
    store = store or Store()
    # Parse the original text so names and gift descriptions do not need quotes.
    raw = context.message.content.split(None,1)
    text = raw[1].strip() if len(raw)>1 else ''
    if not text or text.lower()=='help':
        await context.send(HELP)
        return
    action,_,tail = text.partition(' ')
    action = action.lower()
    if action=='track':
        if tail.strip():
            raise ValueError('Use `$farmmasgifts track` with no extra arguments.')
        if not any(role.id==COUNCIL_ROLE for role in context.author.roles):
            raise ValueError('Only Council can set up the gift tracker.')
        async with lock:
            channel, count = await sync_tracking(context.guild, store, now.astimezone(ST).year)
        await context.send(f'{channel.mention}: {count} Farmmas days synced.')
        return
    if action=='set':
        match = re.fullmatch(r'(\S+)\s+(items|bundle)\s+([^:\n]+):\s*(.+)',tail,re.I)
        if not match:
            raise ValueError('Use $farmmasgifts set 12/9 items Title: gift 1 | gift 2 | gift 3 | gift 4 | gift 5 (or bundle).')
        when,mode,title,body = match.groups()
        year,day = parse_date(when,now)
        title,mode,prizes = title.strip(),mode.lower(),[p.strip() for p in body.split('|')]
        validate(title,mode,prizes)
        async with lock:
            store.configure(year,day,title,mode,prizes,context.author.id,now)
        await context.send(f'Saved Day {day-8}: **{plain(title)}** ({mode}). '
                           f'Use `$farmmasgifts preview 12/{day}/{year}` to see it. '
                           'Amounts in bundles are per winner.')
        await tick(guild=context.guild,store=store,now=now)
        return
    if action in ('preview','show'):
        year,day = parse_date(tail.strip(),now)
        gift = store.gift(year,day)
        if not gift:
            raise ValueError('No gifts configured for that date yet. Use `$farmmasgifts set …`.')
        if gift['state']=='draft':
            raise ValueError('That day still needs confirmation: '+gift['blocked'])
        end = datetime.fromtimestamp(gift['end_at'],timezone.utc) if gift['end_at'] else datetime(year,12,day,14,tzinfo=ST)+timedelta(days=2)
        await context.send(announcement(gift,end).replace('@everyone','[everyone ping]'),allowed_mentions=discord.AllowedMentions.none())
        return
    if action=='status':
        if tail.strip():
            raise ValueError('Use `$farmmasgifts status` with no extra arguments.')
        year = now.astimezone(ST).year
        lines = [f'**Farmmas {year} — gift schedule**']
        for day in range(9,21):
            gift = store.gift(year,day)
            if not gift:
                lines.append(f'12/{day}: Not configured')
                continue
            line = f"12/{day}: {plain(gift['title'])} — {gift['state']}"
            if gift['start_id']:
                line += f" · https://discord.com/channels/{GUILD_ID}/{CHANNEL_ID}/{gift['start_id']}"
            if gift['blocked']:
                line += '\n  '+gift['blocked']
            lines.append(line)
        page = ''
        for line in lines:
            if len(page)+len(line)+1>1900:
                await context.send(page,allowed_mentions=discord.AllowedMentions.none())
                page = ''
            page += line+'\n'
        if page:
            await context.send(page,allowed_mentions=discord.AllowedMentions.none())
        return
    raise ValueError('Use `$farmmasgifts help`, `set`, `preview`, `status`, or `track`.')
