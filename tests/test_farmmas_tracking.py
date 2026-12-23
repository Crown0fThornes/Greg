from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock

from commands import farmmas_gifts as gifts


class TrackingTest(unittest.IsolatedAsyncioTestCase):
    async def test_backfill_and_refresh_preserve_posts_and_marks(self):
        with TemporaryDirectory() as d:
            db = gifts.Store(Path(d) / 'gifts.sqlite3')
            now = datetime(2026, 12, 21, tzinfo=timezone.utc)
            for day, mode, prizes in [
                (19, 'bundle', ['Cream', 'Cheese']),
                (20, 'items', ['1 Farm Pass']+['89 BEMs']*4),
            ]:
                db.configure(2026,day,'Farmmas',mode,prizes,1,now)
            with db.connect() as c:
                c.execute('UPDATE gift SET start_id=1 WHERE day=19')
            guild = NS(id=gifts.GUILD_ID, default_role=object(), me=NS(id=999))
            category = Mock(spec=gifts.discord.CategoryChannel)
            category.id = gifts.TRACK_CATEGORY
            category.guild = guild
            category.permissions_for.return_value = NS(view_channel=False)
            channel = Mock(spec=gifts.discord.TextChannel)
            channel.name = gifts.TRACK_CHANNEL
            channel.category_id = category.id
            channel.permissions_for.return_value = NS(view_channel=False)
            seen = []
            async def history(*args,**kwargs):
                for m in seen:
                    yield m
            async def send(content,**kwargs):
                self.assertFalse(kwargs['allowed_mentions'].users)
                message = NS(content=content,author=guild.me,reactions=[])
                async def react(emoji):
                    message.reactions.append(NS(me=True, emoji=emoji))
                async def edit(content,**kwargs):
                    message.content = content
                message.add_reaction=AsyncMock(side_effect=react)
                message.edit=AsyncMock(side_effect=edit)
                seen.append(message)
                return message
            channel.history=history
            channel.send=AsyncMock(side_effect=send)
            guild.fetch_channel=AsyncMock(return_value=category)
            guild.fetch_channels=AsyncMock(return_value=[])
            guild.create_text_channel=AsyncMock(return_value=channel)
            _, count = await gifts.sync_tracking(guild,db,2026)
            self.assertEqual(count,1)
            self.assertIn('Farmmas Day 11',seen[0].content)
            self.assertIn('Full bundle',seen[0].content)
            self.assertNotIn('89 BEMs',seen[0].content)
            self.assertEqual([r.emoji for r in seen[0].reactions],list(gifts.TRACK_REACTIONS))
            guild.create_text_channel.assert_awaited_once()
            guild.fetch_channels.return_value = [channel]
            seen[0].reactions.append(NS(me=False,emoji='1️⃣'))
            with db.connect() as c:
                c.execute("UPDATE gift SET winners='[1,2,3,4,5]' WHERE day=19")
                c.execute('UPDATE gift SET start_id=2 WHERE day=20')
            _, count = await gifts.sync_tracking(guild,db,2026)
            self.assertEqual(count,2)
            self.assertEqual(len(seen),2)
            self.assertEqual(seen[1].content.count('89 BEMs'),4)
            self.assertIn('<@1>',seen[0].content)
            self.assertEqual(len(seen[0].reactions),6)
            seen[0].edit.assert_awaited_once()
            await gifts.sync_tracking(guild,db,2026)
            channel.send.assert_awaited()
            self.assertEqual(channel.send.await_count,2)
            self.assertEqual(seen[0].add_reaction.await_count,5)
            category.permissions_for.return_value = NS(view_channel=True)
            with self.assertRaisesRegex(ValueError,'visible to @everyone'):
                await gifts.sync_tracking(guild,db,2026)
