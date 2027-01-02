"""Run the real thief loop and SQL mutation helpers with temporary data."""
import ast
from pathlib import Path
import math
import sqlite3
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

import custom_types
from custom_types import Neighbor, Item

SOURCE = Path(__file__).resolve().parents[1] / "commands" / "harvest.py"
FF = 647883751853916162


class SiloThiefTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.db = root / "silo.db"
        self.files = [str(root / f"neighbors{i}.txt") for i in range(10)]
        for file in self.files:
            Path(file).touch()
        marker = patch.object(custom_types, "fNeighbors_names", self.files)
        marker.start()
        self.addCleanup(marker.stop)
        with sqlite3.connect(self.db) as conn:
            conn.execute("CREATE TABLE silo (neighbor_ID INTEGER PRIMARY KEY, wheat INTEGER NOT NULL DEFAULT 0, corn INTEGER NOT NULL DEFAULT 0)")

    def seed(self, wheat, corn, *, security=None, uid=11):
        with sqlite3.connect(self.db) as conn:
            conn.execute("INSERT INTO silo VALUES (?, ?, ?)", (uid, wheat, corn))
        if security is not None:
            n = Neighbor(uid, FF, link=False)
            n.XP = 0
            n.legacyXP = 550
            n.inventory = [Item(f"Silo Security Lvl {security}", "security", -1)]
            n.push()

    def row(self, uid=11):
        with sqlite3.connect(self.db) as conn:
            return conn.execute("SELECT wheat, corn FROM silo WHERE neighbor_ID=?", (uid,)).fetchone()

    async def steal(self, *, rate=.28, block=False):
        channel = NS(send=AsyncMock())
        guild = NS(fetch_channel=AsyncMock(return_value=channel))
        # No roster methods: the thief must continue to target departed silos.
        client = NS(get_guild=lambda _: guild)
        tree = ast.parse(SOURCE.read_text())
        names = {"silo_thief", "delete_silo", "update_silo"}
        funcs = [node for node in tree.body if getattr(node, "name", None) in names]
        for node in funcs:
            node.decorator_list = []
        ns = {
            "Neighbor": Neighbor,
            "sqlite3": NS(connect=lambda *args: sqlite3.connect(self.db), Row=sqlite3.Row),
            "create_silo_table": lambda: None,
            "commands": NS(chance=lambda *_: block),
            "math": math, "floor": math.floor,
            "random": NS(random=lambda: 0, sample=lambda items, k: items[:k],
                         uniform=lambda low, high: rate),
        }
        exec(compile(ast.Module(body=funcs, type_ignores=[]), str(SOURCE), "exec"), ns)
        await ns["silo_thief"](client)
        return [call.args[0] for call in channel.send.await_args_list]

    async def test_strongman_minimum_five_and_no_zero_percent_stall(self):
        self.seed(5, 6, security=1)
        messages = await self.steal()
        self.assertEqual(self.row(), (0, 1))
        self.assertIn("taken ~91%", messages[0])
        self.assertIn("prevent her from stealing 9%", messages[0])
        messages = await self.steal()
        self.assertIsNone(self.row())
        self.assertIn("OBLITERATED", messages[0])

    async def test_unprotected_minimum_ten_and_caps_at_stack_size(self):
        self.seed(9, 11)
        messages = await self.steal()
        self.assertEqual(self.row(), (0, 1))
        self.assertIn("taken ~95%", messages[0])
        await self.steal()
        self.assertIsNone(self.row())
        # Unknown/departed user never gets a new XP record from thief reads.
        self.assertEqual(Neighbor.read_all_neighbors(), [])

    async def test_protected_exactly_five_and_unprotected_exactly_ten_are_wiped(self):
        self.seed(5, 4, security=1)
        messages = await self.steal()
        self.assertIsNone(self.row())
        self.assertIn("OBLITERATED", messages[0])
        self.seed(10, 5, uid=21)
        messages = await self.steal()
        self.assertIsNone(self.row(21))
        self.assertIn("OBLITERATED", messages[0])

    async def test_large_stack_uses_percentage_not_only_minimum(self):
        self.seed(100, 200, security=1)
        await self.steal(rate=.38)
        self.assertEqual(self.row(), (81, 162))

    async def test_password_block_keeps_existing_crops(self):
        self.seed(2, 3, security=2)
        messages = await self.steal(block=True)
        self.assertEqual(self.row(), (2, 3))
        self.assertIn("couldn't crack the password", messages[0])

    async def test_empty_silo_deleted_without_division_by_zero(self):
        self.seed(0, 0)
        messages = await self.steal()
        self.assertIsNone(self.row())
        self.assertIn("OBLITERATED", messages[0])
        self.assertEqual(Neighbor.read_all_neighbors(), [])
