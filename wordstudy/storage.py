"""User-owned notes, bookmarks and reading position, separate from module data."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager, closing
from dataclasses import asdict, dataclass, field
from pathlib import Path
from .references import Reference


@contextmanager
def _transaction(path: Path):
    with closing(sqlite3.connect(path)) as conn:
        with conn:
            yield conn


@dataclass(frozen=True)
class StudyPanePosition:
    """One installed module, its selected topic/term/reference, and viewport."""
    module_key: str = ""
    item: str = ""
    scroll: tuple[int, int] = (0, 0)

    @classmethod
    def from_data(cls, data: object) -> StudyPanePosition:
        if not isinstance(data, dict):
            return cls()
        module_key = data.get("module_key")
        item = data.get("item")
        scroll = data.get("scroll")
        if (not isinstance(scroll, (list, tuple)) or len(scroll) != 2 or
                not all(type(n) is int and 0 <= n <= 2**31 - 1 for n in scroll)):
            scroll = (0, 0)
        return cls(module_key if isinstance(module_key, str) else "",
                   item if isinstance(item, str) else "", tuple(scroll))


@dataclass(frozen=True)
class StudyPosition:
    book: StudyPanePosition = field(default_factory=StudyPanePosition)
    commentary: StudyPanePosition = field(default_factory=StudyPanePosition)
    dictionary: StudyPanePosition = field(default_factory=StudyPanePosition)
    main_tab: str = "Bible"
    study_tab: str = "Commentary"

    @classmethod
    def from_data(cls, data: object) -> StudyPosition:
        if not isinstance(data, dict):
            return cls()
        main_tab = data.get("main_tab")
        study_tab = data.get("study_tab")
        return cls(
            StudyPanePosition.from_data(data.get("book")),
            StudyPanePosition.from_data(data.get("commentary")),
            StudyPanePosition.from_data(data.get("dictionary")),
            main_tab if main_tab in ("Bible", "Books / Maps") else "Bible",
            study_tab if study_tab in ("Commentary", "Dictionary", "Notes") else "Commentary",
        )


class UserData:
    def __init__(self, data_dir: str | Path):
        self.path = Path(data_dir) / "personal.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _transaction(self.path) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS notes (
                    book INTEGER NOT NULL, chapter INTEGER NOT NULL, verse INTEGER NOT NULL,
                    body TEXT NOT NULL, modified TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (book, chapter, verse)
                );
                CREATE TABLE IF NOT EXISTS reading_position (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    module_key TEXT NOT NULL,
                    book INTEGER NOT NULL, chapter INTEGER NOT NULL, verse INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS study_position (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    state TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS bookmarks (
                    book INTEGER NOT NULL, chapter INTEGER NOT NULL, verse INTEGER NOT NULL,
                    PRIMARY KEY (book, chapter, verse)
                );
            """)

    def get_reading_position(self) -> tuple[str, Reference] | None:
        with _transaction(self.path) as conn:
            row = conn.execute(
                "SELECT module_key, book, chapter, verse FROM reading_position WHERE id=1"
            ).fetchone()
        if row is None:
            return None
        module_key, book, chapter, verse = row
        if (not isinstance(module_key, str) or
                not all(type(number) is int for number in (book, chapter, verse)) or
                not (1 <= book <= 66 and chapter > 0 and verse > 0)):
            return None
        return module_key, Reference(book, chapter, verse)

    def save_reading_position(self, module_key: str, ref: Reference) -> None:
        with _transaction(self.path) as conn:
            conn.execute("""INSERT INTO reading_position(id,module_key,book,chapter,verse)
                VALUES(1,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                module_key=excluded.module_key, book=excluded.book,
                chapter=excluded.chapter, verse=excluded.verse""",
                (module_key, ref.book, ref.chapter, ref.verse))

    def get_study_position(self) -> StudyPosition:
        with _transaction(self.path) as conn:
            row = conn.execute("SELECT state FROM study_position WHERE id=1").fetchone()
        if row is None:
            return StudyPosition()
        try:
            return StudyPosition.from_data(json.loads(row[0]))
        except (TypeError, ValueError):
            return StudyPosition()

    def save_study_position(self, state: StudyPosition) -> None:
        with _transaction(self.path) as conn:
            conn.execute("""INSERT INTO study_position(id,state) VALUES(1,?)
                ON CONFLICT(id) DO UPDATE SET state=excluded.state""",
                (json.dumps(asdict(state), ensure_ascii=False),))

    def get_note(self, ref: Reference) -> str:
        with _transaction(self.path) as conn:
            row = conn.execute("SELECT body FROM notes WHERE book=? AND chapter=? AND verse=?",
                               (ref.book, ref.chapter, ref.verse)).fetchone()
        return row[0] if row else ""

    def save_note(self, ref: Reference, body: str) -> None:
        with _transaction(self.path) as conn:
            if body.strip():
                conn.execute("""INSERT INTO notes(book,chapter,verse,body) VALUES(?,?,?,?)
                    ON CONFLICT(book,chapter,verse) DO UPDATE SET body=excluded.body, modified=CURRENT_TIMESTAMP""",
                    (ref.book, ref.chapter, ref.verse, body))
            else:
                conn.execute("DELETE FROM notes WHERE book=? AND chapter=? AND verse=?",
                             (ref.book, ref.chapter, ref.verse))

    def has_bookmark(self, ref: Reference) -> bool:
        with _transaction(self.path) as conn:
            return conn.execute("SELECT 1 FROM bookmarks WHERE book=? AND chapter=? AND verse=?",
                                (ref.book, ref.chapter, ref.verse)).fetchone() is not None

    def toggle_bookmark(self, ref: Reference) -> bool:
        exists = self.has_bookmark(ref)
        with _transaction(self.path) as conn:
            if exists:
                conn.execute("DELETE FROM bookmarks WHERE book=? AND chapter=? AND verse=?",
                             (ref.book, ref.chapter, ref.verse))
            else:
                conn.execute("INSERT INTO bookmarks(book,chapter,verse) VALUES(?,?,?)",
                             (ref.book, ref.chapter, ref.verse))
        return not exists

    def bookmarks(self) -> list[Reference]:
        with _transaction(self.path) as conn:
            return [Reference(*r) for r in conn.execute(
                "SELECT book,chapter,verse FROM bookmarks ORDER BY book,chapter,verse")]
