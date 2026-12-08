"""Attribute SQLite's unreferenced pages to a broken inventory-read overflow chain."""

from collections.abc import Callable
import re
import sqlite3
from typing import BinaryIO

CHECK_LIMIT = 100
_HEADER = "*** in database main ***"
_TREE = re.compile(r"Tree ([0-9]+) page [0-9]+(?: cell [0-9]+)?: .+")
_BROKEN_LINK = re.compile(r"Tree [0-9]+ page ([0-9]+) cell ([0-9]+): invalid page number ([0-9]+)")
_UNUSED = re.compile(r"Page ([0-9]+): never used")


def belongs_to_reads(db: sqlite3.Connection, stream: BinaryIO, results: list[str]) -> bool:
    """Accept a complete global check whose errors are all attributable to inventory reads."""
    if results == ["ok"]:
        return True  # The payload read can still find damage SQLite's quick_check skips.
    roots = {row[0] for row in db.execute(
        "SELECT rootpage FROM sqlite_master WHERE tbl_name = 'inventory_reads' AND rootpage > 0")}
    trees, unused = [], set()
    error_count = 0
    for result in results:
        lines = result.split("\n")
        if lines[0] == _HEADER:
            lines = lines[1:]
        error_count += len(lines)  # SQLite can put many errors in one result row.
        if not lines or error_count >= CHECK_LIMIT:
            return False
        for line in lines:
            if "Freelist" in line or "2nd reference" in line:
                return False
            tree = _TREE.fullmatch(line)
            if tree and int(tree[1]) in roots:
                trees.append(line)
            elif (page := _UNUSED.fullmatch(line)) and int(page[1]) not in unused:
                unused.add(int(page[1]))
            else:
                return False
    if not trees or not unused:
        return bool(trees)
    if len(trees) != 1 or not (broken := _BROKEN_LINK.fullmatch(trees[0])):
        return False
    return _accounts_for_unused(db, stream, tuple(map(int, broken.groups())), unused)


def _varint(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    for pos in range(offset, offset + 9):
        byte = data[pos]
        if pos == offset + 8:
            return (value << 8) | byte, pos + 1
        value = (value << 7) | (byte & 0x7f)
        if byte < 0x80:
            return value, pos + 1
    raise ValueError("Unterminated SQLite varint")


def _overflow_start(page: bytes, usable: int, cell: int) -> tuple[int, int]:
    """First overflow page and chain length for a rowid-table leaf cell."""
    if page[0] != 0x0d or cell >= int.from_bytes(page[3:5], "big"):
        return 0, 0
    slot = 8 + cell * 2
    start = int.from_bytes(page[slot:slot + 2], "big")
    size, rowid = _varint(page, start)
    _, payload = _varint(page, rowid)
    if size <= usable - 35:
        return 0, 0
    # SQLite file format §1.6 and §1.7: the local part is followed by the overflow pointer.
    capacity = usable - 4
    minimum = (usable - 12) * 32 // 255 - 23
    local = minimum + (size - minimum) % capacity
    if local > usable - 35:
        local = minimum
    pointer = payload + local
    if pointer + 4 > usable:
        return 0, 0
    return int.from_bytes(page[pointer:pointer + 4], "big"), (size - local + capacity - 1) // capacity


def _remaining_pages(next_page: Callable[[int], int], first: int, total: int, invalid: int, page_count: int) -> int:
    seen = set()
    while 1 < first <= page_count and first not in seen and len(seen) < total:
        seen.add(first)
        first = next_page(first)
    return total - len(seen) if first == invalid else 0


def _accounts_for_unused(db: sqlite3.Connection, stream: BinaryIO, broken: tuple[int, int, int], unused: set[int]) -> bool:
    leaf, cell, invalid = broken
    size = db.execute("PRAGMA page_size").fetchone()[0]
    page_count = db.execute("PRAGMA page_count").fetchone()[0]
    if not 1 < leaf <= page_count or 0 < invalid <= page_count or any(not 1 < page <= page_count for page in unused):
        return False
    # The caller holds a SQLite read transaction. Raw reads must refer to that same snapshot.
    header = stream.read(100)
    if len(header) != 100 or header[18:20] != b"\x01\x01":  # WAL pages may only exist in the SQLite snapshot.
        return False
    usable = size - header[20]

    def read_page(number: int, count: int) -> bytes:
        stream.seek((number - 1) * size)
        data = stream.read(count)
        if len(data) != count:
            raise ValueError("Short SQLite page")
        return data

    def next_page(number: int) -> int:
        return int.from_bytes(read_page(number, 4), "big")

    try:
        first, total = _overflow_start(read_page(leaf, size), usable, cell)
        if not total or total > page_count or _remaining_pages(next_page, first, total, invalid, page_count) != len(unused):
            return False
        links = {page: next_page(page) for page in unused}
    except (ValueError, IndexError):
        return False
    # All unused pages must form the single missing tail, with exactly the required length.
    heads = unused.difference(links.values())
    if len(heads) != 1:
        return False
    current = heads.pop()
    for _ in unused:
        if current not in links:
            return False
        current = links.pop(current)
    return current == 0
