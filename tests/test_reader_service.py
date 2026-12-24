"""Headless checks for the wxPython migration's toolkit-neutral state."""
import ast
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fixtures import create_samples
from wordstudy.modules import Library
from wordstudy.reader_service import ReaderSession
from wordstudy.references import Reference
from wordstudy.storage import StudyPanePosition, StudyPosition, UserData


class ReaderSessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.samples = create_samples(root / "fixtures")
        self.library = Library(root / "userdata")

    def test_empty_library_and_initial_import(self):
        session = ReaderSession(self.library)
        self.assertIsNone(session.bible)
        self.assertEqual(session.verses(), [])
        bible = self.library.import_file(self.samples[0])[0]
        session.refresh_modules()
        self.assertEqual(session.bible.path, bible.path)
        self.assertEqual(session.reference, Reference(43, 3, 16))
        self.assertEqual([v.ref.verse for v in session.verses()], [16, 17])

    def test_navigation_and_chapter_changes(self):
        self.library.import_file(self.samples[0])
        session = ReaderSession(self.library)
        session.navigate("John 3:17")
        self.assertEqual(session.reference.verse, 17)
        session.move_chapter(1)
        self.assertEqual(session.reference, Reference(45, 8, 1))
        session.move_chapter(-1)
        self.assertEqual(session.reference, Reference(43, 3, 1))
        with self.assertRaises(ValueError):
            session.navigate("John 7:1")

    def test_removal_falls_back_without_touching_notes(self):
        bible = self.library.import_file(self.samples[0])[0]
        session = ReaderSession(self.library)
        session.save_note("Persist across frontends")
        session.userdata.toggle_bookmark(session.reference)
        self.library.uninstall_module(bible)
        session.refresh_modules()
        self.assertIsNone(session.bible)
        self.assertEqual(session.get_note(), "Persist across frontends")
        self.assertTrue(session.userdata.has_bookmark(session.reference))

    def test_select_uninstalled_module_is_rejected(self):
        other = Library(self.library.data_dir.parent / "other")
        bible = other.import_file(self.samples[0])[0]
        session = ReaderSession(self.library)
        with self.assertRaises(ValueError):
            session.set_bible(bible)

    def _another_bible(self, rows):
        path = self.library.data_dir.parent / "other.bbl.mybible"
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("CREATE TABLE Bible (Book INTEGER, Chapter INTEGER, Verse INTEGER, Scripture TEXT)")
            conn.executemany("INSERT INTO Bible VALUES (?, ?, ?, ?)", rows)
        return self.library.import_file(path)[0]

    def test_reopen_remembers_selected_bible_and_reference(self):
        self.library.import_file(self.samples[0])
        another = self._another_bible([(19, 23, 4, "Another translation")])
        session = ReaderSession(self.library)
        session.set_bible(another)
        session.navigate("Psalms 23:4")
        session.save_reading_position()
        reopened = ReaderSession(Library(self.library.data_dir))
        self.assertEqual(reopened.bible.path, another.path)
        self.assertEqual(reopened.reference, Reference(19, 23, 4))
        self.assertEqual(reopened.verses()[0].raw, "Another translation")

    def test_viewport_override_does_not_change_note_selection(self):
        self.library.import_file(self.samples[0])
        session = ReaderSession(self.library)
        session.save_note("Selected verse note")
        session.save_reading_position(Reference(43, 3, 17))
        self.assertEqual(session.reference, Reference(43, 3, 16))
        self.assertEqual(session.get_note(), "Selected verse note")
        reopened = ReaderSession(Library(self.library.data_dir))
        self.assertEqual(reopened.reference, Reference(43, 3, 17))
        self.assertEqual(reopened.get_note(), "")

    def test_removed_translation_falls_back_to_available_verse(self):
        fallback = self.library.import_file(self.samples[0])[0]
        another = self._another_bible([(43, 3, 18, "Sparse verse")])
        session = ReaderSession(self.library)
        session.set_bible(another)
        session.save_reading_position()
        self.library.uninstall_module(another)
        reopened = ReaderSession(Library(self.library.data_dir))
        self.assertEqual(reopened.bible.path, fallback.path)
        self.assertEqual(reopened.reference, Reference(43, 3, 17))

    def test_empty_library_does_not_overwrite_saved_location(self):
        bible = self.library.import_file(self.samples[0])[0]
        session = ReaderSession(self.library)
        session.navigate("Romans 8:1")
        session.save_reading_position()
        self.library.uninstall_module(bible)
        reopened = ReaderSession(Library(self.library.data_dir))
        self.assertIsNone(reopened.bible)
        self.assertEqual(reopened.reference, Reference(45, 8, 1))
        reopened.save_reading_position()
        self.library.import_file(self.samples[0])
        self.assertEqual(ReaderSession(self.library).reference, Reference(45, 8, 1))

    def test_saved_translation_survives_moving_library(self):
        self.library.import_file(self.samples[0])
        another = self._another_bible([(19, 23, 4, "Another translation")])
        session = ReaderSession(self.library)
        session.set_bible(another)
        session.save_reading_position()
        destination = self.library.data_dir.parent / "moved"
        shutil.move(str(self.library.data_dir), destination)
        reopened = ReaderSession(Library(destination))
        self.assertEqual(reopened.bible.path.name, another.path.name)
        self.assertEqual(reopened.reference, Reference(19, 23, 4))

    def test_invalid_saved_reference_is_ignored(self):
        self.library.import_file(self.samples[0])
        session = ReaderSession(self.library)
        session.save_reading_position(Reference(0, 0, 0))
        reopened = ReaderSession(Library(self.library.data_dir))
        self.assertEqual(reopened.reference, Reference(43, 3, 16))

    def test_study_position_survives_reopening_and_keeps_personal_data(self):
        self.library.import_file(self.samples[0])
        session = ReaderSession(self.library)
        session.navigate("John 3:17")
        session.save_reading_position()
        session.save_note("My note")
        session.toggle_bookmark()
        # Simulate an existing personal database from before study resume.
        with closing(sqlite3.connect(session.userdata.path)) as conn, conn:
            conn.execute("DROP TABLE study_position")
        userdata = UserData(self.library.data_dir)
        self.assertEqual(userdata.get_study_position(), StudyPosition())
        saved = StudyPosition(
            book=StudyPanePosition("bok/book.bok.mybible", "Chapter 2: café", (0, 42)),
            commentary=StudyPanePosition("cmt/notes.cmt.mybible", "John 3:17", (0, 12)),
            dictionary=StudyPanePosition("dct/lexicon.dct.mybible", "G25", (4, 80)),
            main_tab="Books / Maps", study_tab="Dictionary",
        )
        userdata.save_study_position(saved)
        reopened = ReaderSession(Library(self.library.data_dir))
        self.assertEqual(reopened.userdata.get_study_position(), saved)
        self.assertEqual(reopened.reference, Reference(43, 3, 17))
        self.assertEqual(reopened.get_note(), "My note")
        self.assertTrue(reopened.userdata.has_bookmark(reopened.reference))
        reopened.userdata.save_study_position(StudyPosition())
        self.assertEqual(UserData(self.library.data_dir).get_study_position(), StudyPosition())

    def test_bad_study_position_values_are_ignored(self):
        userdata = UserData(self.library.data_dir)
        with closing(sqlite3.connect(userdata.path)) as conn, conn:
            conn.execute("INSERT INTO study_position VALUES(1, ?)", ("not JSON",))
        self.assertEqual(userdata.get_study_position(), StudyPosition())
        with closing(sqlite3.connect(userdata.path)) as conn, conn:
            conn.execute("UPDATE study_position SET state=? WHERE id=1", ("""{
                "book":{"module_key":123,"item":null,"scroll":[-1, 7]},
                "dictionary":{"module_key":"dct/demo","item":"G25","scroll":[true, 99999999999]},
                "commentary":["bad"],
                "main_tab":"Unknown tab","study_tab":{}
            }""",))
        state = userdata.get_study_position()
        self.assertEqual(state.book, StudyPanePosition())
        self.assertEqual(state.commentary, StudyPanePosition())
        self.assertEqual(state.dictionary, StudyPanePosition("dct/demo", "G25"))
        self.assertEqual((state.main_tab, state.study_tab), ("Bible", "Commentary"))

    def test_wx_entrypoints_parse_without_optional_toolkit(self):
        # Ensures CI can validate syntax before wxPython is installed.
        root = Path(__file__).resolve().parent.parent / "wordstudy"
        for filename in ("wx_app.py", "wx_book_view.py", "wx_main.py", "reader_service.py"):
            with self.subTest(filename=filename):
                ast.parse((root / filename).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
