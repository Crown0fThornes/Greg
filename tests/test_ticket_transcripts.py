from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

import discord

import ticket_transcripts as transcripts


UID = 700000000000000001
OTHER = 700000000000000002
ORIGIN = 700000000000000003


def iterate(items):
    async def generator():
        for item in items:
            yield item
    return generator()


class TicketTranscriptTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.data = {}
        remember = patch.object(transcripts.manager, "remember", side_effect=self.remember)
        remember.start()
        self.addCleanup(remember.stop)
        self.owner = NS(id=UID, name="actual_username", display_name="Farm nickname")
        self.staff = NS(id=OTHER)
        self.me = NS(id=999)
        self.default = object()
        self.guild = NS(id=transcripts.FF.guild, me=self.me, default_role=self.default, chunked=True,
                        get_member=lambda uid: self.owner if uid == UID else None)
        self.target = self.channel(transcripts.DESTINATION_ID, readers=[self.staff, self.me])
        self.old = self.channel(transcripts.LEGACY_ID, readers=[self.staff, self.me])
        self.origin = self.channel(ORIGIN, readers=[self.staff, self.me])
        self.origin.topic = str(UID)
        self.output = self.channel(40, readers=[self.staff, self.me])
        self.context = NS(guild=self.guild, author=self.staff, channel=self.output)
        channels = {c.id: c for c in (self.target, self.old, self.origin, self.output)}
        self.guild.fetch_channel = AsyncMock(side_effect=channels.__getitem__)
        self.guild.get_channel = channels.get

    def remember(self, key, value=Ellipsis):
        if value is not Ellipsis:
            self.data[key] = value
        return self.data.get(key)

    def channel(self, cid, *, readers):
        ch = Mock(spec=discord.TextChannel)
        ch.id, ch.guild, ch.members = cid, self.guild, readers
        def permissions(member):
            permitted = member in ch.members
            return NS(view_channel=permitted, read_message_history=permitted)
        ch.permissions_for = permissions
        ch.history = Mock(side_effect=lambda **_: iterate([]))
        ch.send = AsyncMock()
        ch.fetch_message = AsyncMock()
        return ch

    def msg(self, serial, content, *files, author=None):
        ts = discord.utils.time_snowflake(datetime(2027, 1, 20, tzinfo=timezone.utc))
        return NS(id=ts+serial, content=content, attachments=[NS(filename=x) for x in files],
                  author=author or self.me)

    async def test_new_transcript_and_sender_metadata_share_one_unpinged_message(self):
        row = NS(created_at=datetime(2027, 1, 20, tzinfo=timezone.utc), author=self.owner,
                 clean_content="Private ticket details")
        self.origin.history.side_effect = lambda **_: iterate([row])
        sent = self.msg(10, "")
        uploads = []

        async def send(content, *, file, allowed_mentions):
            uploads.append((content, file.filename, file.fp.read(), allowed_mentions.to_dict()))
            return sent

        self.target.send.side_effect = send
        self.target.fetch_message.return_value = sent
        self.assertIs(await transcripts.publish(self.guild, ORIGIN), sent)
        content, filename, data, allowed_mentions = uploads[0]
        self.assertIn(f"Ticket transcript for <@{UID}>\nID: {UID}\nUsername: actual\\_username", content)
        self.assertEqual(filename, f"ticket-transcript-{ORIGIN}.txt")
        self.assertIn(b"Private ticket details", data)
        self.assertEqual(allowed_mentions, {"parse": []})
        self.old.send.assert_not_awaited()
        self.assertIs(await transcripts.publish(self.guild, ORIGIN), sent)
        self.target.send.assert_awaited_once()

    async def test_unapproved_new_audience_blocks_transcript_before_reading_ticket(self):
        self.target.members.append(self.owner)
        with self.assertRaises(transcripts.UnsafeTranscriptDestination):
            await transcripts.publish(self.guild, ORIGIN)
        self.origin.history.assert_not_called()
        self.target.send.assert_not_awaited()

    async def test_monthly_cleanup_only_deletes_old_verified_files(self):
        now = datetime(2027, 2, 23, tzinfo=timezone.utc)
        old = (now - timedelta(days=40)).timestamp()
        fresh = (now - timedelta(days=10)).timestamp()
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name, timestamp in (("verified", old), ("different", old), ("missing", old),
                                    ("fresh", fresh), ("member-upload", old)):
                path = folder / f"transcript_of_{name}.txt"
                path.write_bytes(b"ticket")
                os.utime(path, (timestamp, timestamp))
            unrelated = folder / "important.txt"
            unrelated.write_bytes(b"ticket")
            link = folder / "transcript_of_link.txt"
            link.symlink_to(unrelated)

            def archived(name, body, author=self.me):
                attachment = NS(filename=f"transcript_of_{name}.txt", size=len(body),
                                read=AsyncMock(return_value=body))
                return NS(author=author, attachments=[attachment])

            posted = [archived("verified", b"ticket"), archived("different", b"wrong!"),
                      archived("fresh", b"ticket"), archived("link", b"ticket"),
                      archived("member-upload", b"ticket", author=self.staff)]
            self.old.history.side_effect = lambda **_: iterate(posted)
            self.assertEqual(await transcripts.cleanup_legacy_files(self.guild, directory=folder, now=now), 1)
            self.assertFalse((folder / "transcript_of_verified.txt").exists())
            for name in ("different", "missing", "fresh", "member-upload", "link"):
                self.assertTrue((folder / f"transcript_of_{name}.txt").exists())
            self.assertTrue(unrelated.exists())
            self.assertEqual(await transcripts.cleanup_legacy_files(self.guild, directory=folder, now=now), 0)
            self.old.history.assert_called_once()
            self.assertEqual(await transcripts.cleanup_legacy_files(
                self.guild, directory=folder, now=now + timedelta(days=31)), 1)
            self.assertFalse((folder / "transcript_of_fresh.txt").exists())

    async def test_failed_attachment_download_keeps_file_and_allows_retry(self):
        now = datetime(2027, 2, 23, tzinfo=timezone.utc)
        old = (now - timedelta(days=40)).timestamp()
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "transcript_of_test.txt"
            path.write_bytes(b"one")
            os.utime(path, (old, old))
            error = discord.HTTPException(NS(status=503, reason="Service unavailable"), "Retry")
            attachment = NS(filename=path.name, size=3, read=AsyncMock(side_effect=[error, b"one"]))
            self.old.history.side_effect = lambda **_: iterate([NS(author=self.me, attachments=[attachment])])
            with self.assertRaises(discord.HTTPException):
                await transcripts.cleanup_legacy_files(self.guild, directory=folder, now=now)
            self.assertTrue(path.exists())
            self.assertNotIn(transcripts.LEGACY_CLEANUP_MONTH, self.data)
            self.assertEqual(await transcripts.cleanup_legacy_files(self.guild, directory=folder, now=now), 1)

    async def test_rolodex_links_original_legacy_attachment_and_open_and_archived_tickets(self):
        file_message = self.msg(1, "", "transcript_of_old-farm.txt")
        summary = self.msg(2, "An old Greg support ticket, old-farm has been transcribed and deleted (6 months+ no activity).")
        owner = self.msg(3, f"ID: {UID}")
        forged = self.msg(4, f"ID: {OTHER}", author=self.staff)
        self.old.history.side_effect = lambda **_: iterate([file_message, summary, owner, forged])
        new = self.msg(10, f"Ticket transcript for <@{UID}>\nID: {UID}\nUsername: a_farm\nTicket channel ID: {ORIGIN}",
                       f"ticket-transcript-{ORIGIN}.txt")
        self.target.history.side_effect = lambda **_: iterate([new])
        archived = self.channel(ORIGIN+1, readers=[self.staff, self.me])
        archived.topic = str(UID)
        unrelated = self.channel(ORIGIN+2, readers=[self.staff, self.me])
        unrelated.topic = str(OTHER)
        with patch.object(transcripts.manager, "category_snapshot", side_effect=[([], [self.origin, unrelated]), ([], [archived])]):
            result = "\n".join(await transcripts.profile_links(self.context, {UID}))
        self.assertIn(f"[Open ticket](https://discord.com/channels/{self.guild.id}/{ORIGIN})", result)
        self.assertIn(f"[Archived ticket](https://discord.com/channels/{self.guild.id}/{archived.id})", result)
        self.assertIn(transcripts.message_link(self.guild.id, self.old.id, file_message.id), result)
        self.assertIn(transcripts.message_link(self.guild.id, self.target.id, new.id), result)
        self.assertNotIn(str(summary.id), result)
        self.assertNotIn(str(unrelated.id), result)

    async def test_rolodex_never_scans_or_posts_private_links_into_public_channel(self):
        self.output.members.append(self.default)
        with patch.object(transcripts.manager, "category_snapshot") as snapshot:
            self.assertEqual(await transcripts.profile_links(self.context, {UID}), [])
        snapshot.assert_not_awaited()
        self.old.history.assert_not_called()

    async def test_rolodex_omits_links_when_another_reader_cannot_open_them(self):
        self.output.members.append(self.owner)
        with patch.object(transcripts.manager, "category_snapshot", side_effect=[([], [self.origin]), ([], [])]):
            self.assertEqual(await transcripts.profile_links(self.context, {UID}), [])
        self.old.history.assert_not_called()
        self.target.history.assert_not_called()
