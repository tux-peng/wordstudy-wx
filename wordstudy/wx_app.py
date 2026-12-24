"""Cross-platform wxPython frontend for WordStudy."""
from __future__ import annotations

import sqlite3
from dataclasses import replace

import wx
import wx.stc as stc

from .markup import plain_text, styled_spans
from .wx_book_view import BookArticleView
from .wx_module_manager import ModuleManagerDialog
from .modules import Library, Module, ModuleError
from .preferences import COLOR_SCHEMES, DisplayPreferences, reader_color_values
from .reader_service import ReaderSession
from .references import BOOKS, Reference
from .storage import StudyPanePosition, StudyPosition

STYLE_TEXT = 0
STYLE_NUMBER = 1
STYLE_RED = 2
STYLE_BOLD = 3
STYLE_ITALIC = 4
STYLE_LINK = 5


def font_from_description(description: str) -> wx.Font:
    """Convert the shared Pango-style font description to a native wx font."""
    parts = description.strip().split()
    size = 13
    if parts and parts[-1].replace(".", "", 1).isdigit():
        try:
            size = round(float(parts.pop()))
        except ValueError:
            pass
    style_tokens = {"bold", "italic", "oblique", "light", "thin", "medium",
                    "semibold", "demibold", "heavy", "black"}
    face_parts = [part for part in parts if part.casefold() not in style_tokens]
    styles = {part.casefold() for part in parts if part.casefold() in style_tokens}
    face = " ".join(face_parts) or "Sans"
    info = wx.FontInfo(max(6, min(72, size))).FaceName(face)
    info.Bold("bold" in styles or "semibold" in styles or "demibold" in styles
              or "heavy" in styles or "black" in styles)
    info.Italic("italic" in styles or "oblique" in styles)
    font = wx.Font(info)
    if font.IsOk():
        return font
    fallback = wx.SystemSettings.GetFont(wx.SYS_DEFAULT_GUI_FONT)
    fallback.SetPointSize(max(6, min(72, size)))
    return fallback


def font_description_from_wx(font: wx.Font) -> str:
    """Store selected wx fonts in the existing Pango-style preference format."""
    face = font.GetFaceName() or "Sans"
    parts = [face]
    if font.GetWeight() >= wx.FONTWEIGHT_BOLD:
        parts.append("Bold")
    if font.GetStyle() != wx.FONTSTYLE_NORMAL:
        parts.append("Italic")
    parts.append(str(max(6, font.GetPointSize())))
    return " ".join(parts)


def font_button_label(description: str) -> str:
    font = font_from_description(description)
    return f"{font.GetFaceName() or 'System'} — {font.GetPointSize()} pt"


COLOR_SCHEME_LABELS = {
    "default": "Default",
    "solarized-light": "Solarized Light",
    "solarized-dark": "Solarized Dark",
    "custom": "Custom",
}


def set_color_button(button: wx.Button, value: str) -> None:
    """Show a hex color as a readable native button swatch."""
    color = wx.Colour(value)
    button.SetLabel(value.upper())
    button.SetBackgroundColour(color)
    brightness = color.Red() * 299 + color.Green() * 587 + color.Blue() * 114
    button.SetForegroundColour(wx.BLACK if brightness >= 145000 else wx.WHITE)
    button.Refresh()


def make_reader(parent: wx.Window) -> stc.StyledTextCtrl:
    view = stc.StyledTextCtrl(parent, style=wx.BORDER_NONE)
    view.SetWrapMode(stc.STC_WRAP_WORD)
    view.SetWrapVisualFlags(stc.STC_WRAPVISUALFLAG_NONE)
    view.SetMarginWidth(0, 0)
    view.SetMarginWidth(1, 0)
    view.SetMarginWidth(2, 0)
    view.SetTabWidth(4)
    view.SetCaretWidth(0)
    view.SetUseHorizontalScrollBar(False)
    view.StyleSetFaceName(STYLE_TEXT, "Georgia" if wx.Platform == "__WXMSW__" else "Noto Serif")
    view.StyleSetSize(STYLE_TEXT, 13)
    view.StyleClearAll()
    view.StyleSetForeground(STYLE_NUMBER, wx.Colour(65, 105, 155))
    view.StyleSetBold(STYLE_NUMBER, True)
    view.StyleSetForeground(STYLE_RED, wx.Colour(180, 30, 42))
    view.StyleSetBold(STYLE_BOLD, True)
    view.StyleSetItalic(STYLE_ITALIC, True)
    view.StyleSetForeground(STYLE_LINK, wx.Colour(45, 105, 180))
    view.StyleSetUnderline(STYLE_LINK, True)
    view.StyleSetHotSpot(STYLE_LINK, True)
    view.SetReadOnly(True)
    return view


def render_segments(view: stc.StyledTextCtrl, segments: list[tuple[str, int]]) -> None:
    """Apply UTF-8 byte-counted styles as required by Scintilla."""
    view.SetReadOnly(False)
    try:
        view.SetText("".join(text for text, _style in segments))
        view.StartStyling(0)
        for text, style in segments:
            view.SetStyling(len(text.encode("utf-8")), style)
        view.SetFirstVisibleLine(0)
    finally:
        view.SetReadOnly(True)


def segments_from_markup(raw: str, module: Module | None = None, *,
                         bible: bool = False, book: int | None = None,
                         preferences=None,
                         link_ranges: list[tuple[int, int, str]] | None = None,
                         start_offset: int = 0,
                         single_line: bool = False) -> list[tuple[str, int]]:
    """Convert safe module markup to Scintilla styles and optional link ranges.

    Link offsets are UTF-8 byte positions because Scintilla reports byte
    offsets, not Python character indexes.
    """
    options = {}
    if bible and preferences is not None:
        options = dict(
            format=module.format if module else "mysword",
            book=book,
            show_strongs=preferences.show_strongs,
            show_morphology=preferences.show_morphology,
            words_of_christ_red=preferences.words_of_christ_red,
        )
    parts = []
    offset = start_offset
    for span in styled_spans(raw, bible=bible, **options):
        if span.image:
            text = f"[Image: {span.image}]"
            parts.append((text, STYLE_LINK))
            offset += len(text.encode("utf-8"))
            continue
        text = span.text.replace("\r", " ").replace("\n", " ") if single_line else span.text
        style = (STYLE_LINK if span.link else STYLE_RED if "red" in span.styles
                 else STYLE_BOLD if "bold" in span.styles or "heading" in span.styles
                 else STYLE_ITALIC if "italic" in span.styles else STYLE_TEXT)
        byte_length = len(text.encode("utf-8"))
        if span.link and byte_length and link_ranges is not None:
            link_ranges.append((offset, offset + byte_length, span.link))
        parts.append((text, style))
        offset += byte_length
    return parts


class WordStudyWxFrame(wx.Frame):
    def __init__(self, library: Library | None = None) -> None:
        super().__init__(None, title="WordStudy", size=(1310, 850))
        self.session = ReaderSession(library)
        self._updating = False
        self._sync_guard = False
        self._text_zoom = 0
        self._note_ref: Reference | None = None
        self._reading_anchor_line: int | None = None
        self._verse_lines: dict[stc.StyledTextCtrl, list[tuple[int, int]]] = {}
        self._link_ranges: dict[stc.StyledTextCtrl, list[tuple[int, int, str]]] = {}
        self.search_hits = []
        self.book_modules: list[Module] = []
        self.dictionary_modules: list[Module] = []
        self.commentary_modules: list[Module] = []
        self.current_article: tuple[Module, str] | None = None
        self._commentary_reference: Reference | None = None
        self._dictionary_lookup_term = ""
        self._pending_study_scroll: dict[str, tuple[int, int]] = {}
        self._build_ui()
        self.apply_display_preferences()
        self.CreateStatusBar()
        self.refresh_modules(restore=self.session.userdata.get_study_position())
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Show()
        wx.CallAfter(self._apply_study_scroll)

    def _build_ui(self) -> None:
        panel = wx.Panel(self)
        root = wx.BoxSizer(wx.VERTICAL)
        panel.SetSizer(root)

        controls = wx.BoxSizer(wx.HORIZONTAL)
        root.Add(controls, 0, wx.EXPAND | wx.ALL, 6)
        controls.Add(wx.StaticText(panel, label="Bible:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        self.bible_choice = wx.Choice(panel)
        self.bible_choice.SetMinSize((180, -1))
        controls.Add(self.bible_choice, 0, wx.RIGHT, 8)
        controls.Add(wx.StaticText(panel, label="Parallel:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        self.parallel_toggle = wx.CheckBox(panel, label="Show")
        controls.Add(self.parallel_toggle, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        self.parallel_choice = wx.Choice(panel)
        self.parallel_choice.SetMinSize((145, -1))
        controls.Add(self.parallel_choice, 0, wx.RIGHT, 5)
        self.sync_check = wx.CheckBox(panel, label="Sync scroll by verse")
        self.sync_check.SetValue(True)
        controls.Add(self.sync_check, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 10)
        self.zoom_out_button = wx.Button(panel, label="Zoom −")
        self.zoom_in_button = wx.Button(panel, label="Zoom +")
        self.zoom_out_button.SetToolTip("Decrease reading text size")
        self.zoom_in_button.SetToolTip("Increase reading text size")
        controls.Add(self.zoom_out_button, 0, wx.RIGHT, 4)
        controls.Add(self.zoom_in_button, 0, wx.RIGHT, 6)
        self.zoom_out_button.Bind(wx.EVT_BUTTON, lambda _event: self.zoom_text(-1))
        self.zoom_in_button.Bind(wx.EVT_BUTTON, lambda _event: self.zoom_text(1))
        controls.AddStretchSpacer(1)
        self.preferences_button = wx.Button(panel, label="Preferences")
        self.preferences_button.SetToolTip("Display options and Add/Remove Modules")
        controls.Add(self.preferences_button, 0)
        self.preferences_button.Bind(wx.EVT_BUTTON, self.on_preferences)

        # The study notebook stays at the right of BOTH main tabs.
        # Bible book/chapter navigation belongs only to the Bible tab, not
        # to the Books / Maps article reader.
        right = wx.SplitterWindow(panel, style=wx.SP_LIVE_UPDATE | wx.SP_3D)
        right.SetMinimumPaneSize(225)
        root.Add(right, 1, wx.EXPAND)

        self.main_tabs = wx.Notebook(right)
        bible_page = wx.Panel(self.main_tabs)
        self.bible_page = bible_page
        self.main_tabs.AddPage(bible_page, "Bible", select=True)
        bible_layout = wx.BoxSizer(wx.VERTICAL)
        bible_page.SetSizer(bible_layout)

        # Compact cascading selectors leave the full Bible pane for reading.
        navigation = wx.BoxSizer(wx.HORIZONTAL)
        self.bible_book_choice = wx.Choice(bible_page)
        self.chapter_choice = wx.Choice(bible_page)
        self.verse_choice = wx.Choice(bible_page)
        for label, choice, width, proportion in (
            ("Book:", self.bible_book_choice, 145, 1),
            ("Chapter:", self.chapter_choice, 70, 0),
            ("Verse:", self.verse_choice, 70, 0),
        ):
            navigation.Add(wx.StaticText(bible_page, label=label),
                           0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 5)
            choice.SetMinSize((width, -1))
            navigation.Add(choice, proportion, wx.EXPAND | wx.RIGHT, 10)
        bible_layout.Add(navigation, 0, wx.EXPAND | wx.ALL, 6)

        reader_panel = wx.Panel(bible_page)
        reader_layout = wx.BoxSizer(wx.VERTICAL)
        reader_panel.SetSizer(reader_layout)
        bible_layout.Add(reader_panel, 1, wx.EXPAND)
        self.chapter_title = wx.StaticText(
            reader_panel, label="Import a Bible module to start"
        )
        reader_layout.Add(self.chapter_title, 0, wx.ALL, 8)
        self.reader_split = wx.SplitterWindow(
            reader_panel, style=wx.SP_LIVE_UPDATE | wx.SP_3D
        )
        self.reader_split.SetMinimumPaneSize(100)
        reader_layout.Add(self.reader_split, 1, wx.EXPAND)
        self.primary_view = make_reader(self.reader_split)
        self.parallel_view = make_reader(self.reader_split)
        # Splitter.Initialize manages only the primary pane. Hide the other
        # child explicitly or wxGTK can paint it over the Bible on startup.
        self.parallel_view.Hide()
        self.reader_split.Initialize(self.primary_view)

        self._build_books_tab()

        self.study = wx.Notebook(right)
        right.SplitVertically(self.main_tabs, self.study, 790)
        self._build_study()
        self._bind_events()

    def _build_books_tab(self) -> None:
        """Give books and map collections the full central reader width."""
        page = wx.Panel(self.main_tabs)
        self.main_tabs.AddPage(page, "Books / Maps")
        layout = wx.BoxSizer(wx.VERTICAL)
        page.SetSizer(layout)

        module_bar = wx.BoxSizer(wx.HORIZONTAL)
        layout.Add(module_bar, 0, wx.EXPAND | wx.ALL, 6)
        module_bar.Add(wx.StaticText(page, label="Book / map module:"),
                       0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.book_choice = wx.Choice(page)
        module_bar.Add(self.book_choice, 1, wx.EXPAND)

        books_split = wx.SplitterWindow(page, style=wx.SP_LIVE_UPDATE | wx.SP_3D)
        books_split.SetMinimumPaneSize(140)
        layout.Add(books_split, 1, wx.EXPAND)

        contents_panel = wx.Panel(books_split)
        contents_layout = wx.BoxSizer(wx.VERTICAL)
        contents_panel.SetSizer(contents_layout)
        contents_layout.Add(wx.StaticText(contents_panel, label="TABLE OF CONTENTS"),
                            0, wx.ALL, 7)
        self.topic_list = wx.ListBox(contents_panel)
        contents_layout.Add(self.topic_list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 5)

        article_panel = wx.Panel(books_split)
        article_layout = wx.BoxSizer(wx.VERTICAL)
        article_panel.SetSizer(article_layout)
        self.article_view = BookArticleView(article_panel)
        article_layout.Add(self.article_view, 1, wx.EXPAND)

        images_row = wx.BoxSizer(wx.HORIZONTAL)
        article_layout.Add(images_row, 0, wx.EXPAND | wx.ALL, 6)
        images_row.Add(wx.StaticText(article_panel, label="Map image:"),
                       0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.article_images = wx.Choice(article_panel)
        self.article_image_names: list[str] = []
        images_row.Add(self.article_images, 1, wx.EXPAND | wx.RIGHT, 6)
        image_button = wx.Button(article_panel, label="Open image")
        images_row.Add(image_button, 0)

        books_split.SplitVertically(contents_panel, article_panel, 240)
        self.book_choice.Bind(wx.EVT_CHOICE, self.on_book_module)
        self.topic_list.Bind(wx.EVT_LISTBOX, self.on_topic_selected)
        image_button.Bind(wx.EVT_BUTTON, self.on_open_image)

    def _study_page(self, name: str) -> tuple[wx.Panel, wx.BoxSizer]:
        page = wx.Panel(self.study)
        sizer = wx.BoxSizer(wx.VERTICAL)
        page.SetSizer(sizer)
        self.study.AddPage(page, name)
        return page, sizer

    def _build_study(self) -> None:
        page, layout = self._study_page("Commentary")
        self.commentary_choice = wx.Choice(page)
        layout.Add(self.commentary_choice, 0, wx.EXPAND | wx.ALL, 6)
        self.commentary_view = make_reader(page)
        layout.Add(self.commentary_view, 1, wx.EXPAND)

        page, layout = self._study_page("Dictionary")
        # Stack the module selector above the lookup row: the study pane
        # is narrow and neither input should be squeezed to a few pixels.
        self.dictionary_choice = wx.Choice(page)
        layout.Add(self.dictionary_choice, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 5)
        lookup_row = wx.BoxSizer(wx.HORIZONTAL)
        layout.Add(lookup_row, 0, wx.EXPAND | wx.ALL, 5)
        self.dictionary_term = wx.TextCtrl(page, style=wx.TE_PROCESS_ENTER)
        lookup_row.Add(self.dictionary_term, 1, wx.EXPAND | wx.RIGHT, 5)
        lookup = wx.Button(page, label="Look up")
        lookup_row.Add(lookup, 0)
        self.dictionary_view = make_reader(page)
        layout.Add(self.dictionary_view, 1, wx.EXPAND)

        page, layout = self._study_page("Notes")
        self.note_label = wx.StaticText(page, label="Personal notes")
        layout.Add(self.note_label, 0, wx.ALL, 6)
        self.notes_edit = wx.TextCtrl(page, style=wx.TE_MULTILINE)
        layout.Add(self.notes_edit, 1, wx.EXPAND | wx.ALL, 5)
        note_row = wx.BoxSizer(wx.HORIZONTAL)
        layout.Add(note_row, 0, wx.EXPAND | wx.ALL, 5)
        save_note = wx.Button(page, label="Save note")
        note_row.Add(save_note, 0, wx.RIGHT, 5)
        self.bookmark_button = wx.Button(page, label="☆ Bookmark")
        note_row.Add(self.bookmark_button, 0)
        self.bookmark_list = wx.ListBox(page, size=(-1, 100))
        layout.Add(wx.StaticText(page, label="Bookmarks"), 0, wx.LEFT, 6)
        layout.Add(self.bookmark_list, 0, wx.EXPAND | wx.ALL, 5)

        page, layout = self._study_page("Search")
        sr = wx.BoxSizer(wx.HORIZONTAL)
        layout.Add(sr, 0, wx.EXPAND | wx.ALL, 5)
        self.search_entry = wx.TextCtrl(page, style=wx.TE_PROCESS_ENTER)
        sr.Add(self.search_entry, 1, wx.RIGHT, 4)
        self.search_scope = wx.Choice(page, choices=["Bible", "Library"])
        self.search_scope.SetSelection(0)
        sr.Add(self.search_scope, 0, wx.RIGHT, 4)
        search_btn = wx.Button(page, label="Search")
        sr.Add(search_btn)
        self.search_list = wx.ListBox(page)
        layout.Add(self.search_list, 1, wx.EXPAND | wx.ALL, 5)

        self.commentary_choice.Bind(wx.EVT_CHOICE, lambda evt: self.refresh_commentary())
        self.dictionary_choice.Bind(wx.EVT_CHOICE, lambda evt: self.lookup_dictionary())
        self.dictionary_term.Bind(wx.EVT_TEXT_ENTER, lambda evt: self.lookup_dictionary())
        lookup.Bind(wx.EVT_BUTTON, lambda evt: self.lookup_dictionary())
        save_note.Bind(wx.EVT_BUTTON, lambda evt: self.save_note())
        self.bookmark_button.Bind(wx.EVT_BUTTON, self.on_bookmark)
        self.bookmark_list.Bind(wx.EVT_LISTBOX_DCLICK, self.on_bookmark_open)
        self.search_entry.Bind(wx.EVT_TEXT_ENTER, self.on_search)
        search_btn.Bind(wx.EVT_BUTTON, self.on_search)
        self.search_list.Bind(wx.EVT_LISTBOX_DCLICK, self.on_search_open)

    def apply_display_preferences(self) -> None:
        """Apply saved fonts, point sizes, wrapping, and reader colors."""
        prefs = self.session.preferences
        bible_font = self.zoomed_font(prefs.bible_font)
        study_font = self.zoomed_font(prefs.study_font)
        notes_font = self.zoomed_font(prefs.notes_font)
        title_font = font_from_description(prefs.title_font)
        palette = reader_color_values(prefs)
        background = wx.Colour(palette["background"])
        foreground = wx.Colour(palette["text"])

        for views, font, wrapping in (
            ((self.primary_view, self.parallel_view), bible_font, prefs.wrap_bible),
            ((self.commentary_view, self.dictionary_view), study_font, prefs.wrap_study),
        ):
            for view in views:
                view.SetBackgroundColour(background)
                view.SetForegroundColour(foreground)
                view.StyleSetBackground(stc.STC_STYLE_DEFAULT, background)
                view.StyleSetForeground(stc.STC_STYLE_DEFAULT, foreground)
                view.StyleSetFont(stc.STC_STYLE_DEFAULT, font)
                view.StyleClearAll()
                for style in range(STYLE_LINK + 1):
                    view.StyleSetFont(style, font)
                    view.StyleSetBackground(style, background)
                    view.StyleSetForeground(style, foreground)
                view.StyleSetForeground(STYLE_NUMBER, wx.Colour(palette["number"]))
                view.StyleSetForeground(STYLE_RED, wx.Colour(palette["red"]))
                view.StyleSetForeground(STYLE_LINK, wx.Colour(palette["link"]))
                view.StyleSetBold(STYLE_NUMBER, True)
                view.StyleSetBold(STYLE_BOLD, True)
                view.StyleSetItalic(STYLE_ITALIC, True)
                view.StyleSetUnderline(STYLE_LINK, True)
                view.StyleSetHotSpot(STYLE_LINK, True)
                view.SetCaretForeground(foreground)
                view.SetWrapMode(
                    stc.STC_WRAP_WORD if wrapping else stc.STC_WRAP_NONE
                )
                view.Refresh()

        self.notes_edit.SetFont(notes_font)
        self.notes_edit.SetBackgroundColour(background)
        self.notes_edit.SetForegroundColour(foreground)
        self.note_label.SetForegroundColour(foreground)
        self.chapter_title.SetFont(title_font)
        self.chapter_title.SetBackgroundColour(background)
        self.chapter_title.SetForegroundColour(foreground)
        self.article_view.set_display_font(study_font)
        self.article_view.set_display_colors(
            palette["background"], palette["text"],
            palette["link"], palette["red"],
        )
        self.update_zoom_buttons()
        self.Layout()

    def zoomed_font(self, description: str) -> wx.Font:
        font = font_from_description(description)
        font.SetPointSize(max(6, min(72, font.GetPointSize() + self._text_zoom)))
        return font

    def zoom_limits(self) -> tuple[int, int]:
        prefs = self.session.preferences
        sizes = [
            font_from_description(description).GetPointSize()
            for description in (prefs.bible_font, prefs.study_font, prefs.notes_font)
        ]
        return 6 - max(sizes), 72 - min(sizes)

    def update_zoom_buttons(self) -> None:
        lower, upper = self.zoom_limits()
        self.zoom_out_button.Enable(self._text_zoom > lower)
        self.zoom_in_button.Enable(self._text_zoom < upper)

    def zoom_text(self, delta: int) -> None:
        """Temporarily resize reading text without changing saved font choices."""
        lower, upper = self.zoom_limits()
        offset = max(lower, min(upper, self._text_zoom + delta))
        if offset == self._text_zoom:
            return
        self._text_zoom = offset
        prefs = self.session.preferences
        previous = self._sync_guard
        self._sync_guard = True
        try:
            for views, description in (
                ((self.primary_view, self.parallel_view), prefs.bible_font),
                ((self.commentary_view, self.dictionary_view), prefs.study_font),
            ):
                size = self.zoomed_font(description).GetPointSize()
                for view in views:
                    # Keep the current document line in view when text rewraps.
                    line = view.DocLineFromVisible(view.GetFirstVisibleLine())
                    view.SetZoom(0)
                    view.StyleSetSize(stc.STC_STYLE_DEFAULT, size)
                    for style in range(STYLE_LINK + 1):
                        view.StyleSetSize(style, size)
                    view.SetFirstVisibleLine(view.VisibleFromDocLine(max(0, line)))
                    view.Refresh()
            self.notes_edit.SetFont(self.zoomed_font(prefs.notes_font))
            article = self.article_view
            position = article.GetViewStart()
            article.set_display_font(self.zoomed_font(prefs.study_font))
            # Reparse the existing HTML with its existing memory-backed images;
            # do not reload the module, discard the topic, or resize maps.
            if article._article_html:
                article.SetPage(article._article_html)
                article.Scroll(*position)
        finally:
            self._sync_guard = previous
        self.update_zoom_buttons()
        self.Layout()
        self.message(f"Text zoom: {self._text_zoom:+d} pt from Preferences")

    def on_preferences(self, event) -> None:
        """Choose reader fonts, point sizes, and a coordinated color palette."""
        prefs = self.session.preferences
        selected = {
            key: getattr(prefs, key)
            for key in (
                "bible_font", "study_font", "notes_font", "title_font",
                "color_scheme", "custom_background", "custom_text",
                "show_strongs", "show_morphology",
            )
        }
        dialog = wx.Dialog(
            self, title="Preferences", size=(680, 660),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        layout = wx.BoxSizer(wx.VERTICAL)
        dialog.SetSizer(layout)
        heading = wx.StaticText(
            dialog,
            label="Choose a typeface, style, and point size for each reading area.",
        )
        layout.Add(heading, 0, wx.EXPAND | wx.ALL, 12)
        grid = wx.FlexGridSizer(0, 2, 9, 12)
        grid.AddGrowableCol(1, 1)
        font_rows = (
            ("bible_font", "Bible text"),
            ("study_font", "Commentary, dictionary and books"),
            ("notes_font", "Personal notes"),
            ("title_font", "Module / chapter title"),
        )
        for key, label in font_rows:
            grid.Add(
                wx.StaticText(dialog, label=label),
                0, wx.ALIGN_CENTER_VERTICAL,
            )
            button = wx.Button(
                dialog, label=font_button_label(selected[key]), size=(300, -1)
            )
            button.SetToolTip("Choose font family, style, and point size")
            button.Bind(
                wx.EVT_BUTTON,
                lambda _evt, field=key, control=button:
                    self._choose_preference_font(dialog, field, control, selected),
            )
            grid.Add(button, 1, wx.EXPAND)
        layout.Add(grid, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 12)

        bible_details = wx.StaticBoxSizer(wx.VERTICAL, dialog, "Bible text details")
        show_strongs = wx.CheckBox(
            dialog, label="Show Strong’s numbers (when provided by the module)"
        )
        show_strongs.SetValue(selected["show_strongs"])
        show_strongs.SetToolTip(
            "Turn off to hide Strong’s numbers without changing the Bible text."
        )
        bible_details.Add(show_strongs, 0, wx.ALL, 5)
        show_morphology = wx.CheckBox(
            dialog, label="Show morphology tags (when provided by the module)"
        )
        show_morphology.SetValue(selected["show_morphology"])
        show_morphology.SetToolTip(
            "Turn off to hide grammatical morphology codes in the Bible reader."
        )
        bible_details.Add(show_morphology, 0, wx.ALL, 5)
        layout.Add(
            bible_details, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12
        )

        layout.Add(wx.StaticLine(dialog), 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)
        layout.Add(
            wx.StaticText(dialog, label="Reading colours"),
            0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12,
        )
        scheme_row = wx.BoxSizer(wx.HORIZONTAL)
        layout.Add(scheme_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        scheme_row.Add(
            wx.StaticText(dialog, label="Colour scheme:"),
            0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 10,
        )
        scheme_choice = wx.Choice(
            dialog,
            choices=[COLOR_SCHEME_LABELS[key] for key in COLOR_SCHEMES],
        )
        scheme_choice.SetSelection(COLOR_SCHEMES.index(selected["color_scheme"]))
        scheme_row.Add(scheme_choice, 1, wx.EXPAND)

        color_grid = wx.FlexGridSizer(0, 2, 8, 12)
        color_grid.AddGrowableCol(1, 1)
        layout.Add(color_grid, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        color_buttons = {}
        for key, label in (
            ("custom_background", "Background colour"),
            ("custom_text", "Text colour"),
        ):
            color_grid.Add(
                wx.StaticText(dialog, label=label),
                0, wx.ALIGN_CENTER_VERTICAL,
            )
            button = wx.Button(dialog, label=selected[key], size=(180, -1))
            button.SetMinSize((180, -1))
            button.SetToolTip("Choose a custom reader colour")
            color_buttons[key] = button
            button.Bind(
                wx.EVT_BUTTON,
                lambda _evt, field=key, control=button:
                    self._choose_preference_color(
                        dialog, field, control, selected, scheme_choice,
                        update_color_controls,
                    ),
            )
            color_grid.Add(button, 1, wx.EXPAND)

        def update_color_controls(_event=None) -> None:
            selected["color_scheme"] = COLOR_SCHEMES[scheme_choice.GetSelection()]
            palette = reader_color_values(replace(prefs, **selected))
            for key, button in color_buttons.items():
                palette_key = "background" if key == "custom_background" else "text"
                set_color_button(button, palette[palette_key])
                button.Enable(selected["color_scheme"] == "custom")

        scheme_choice.Bind(wx.EVT_CHOICE, update_color_controls)
        update_color_controls()
        colour_help = wx.StaticText(
            dialog,
            label=(
                "Solarized presets include matching link and red-letter accents. "
                "Custom lets you choose the reading background and text colours."
            ),
        )
        colour_help.Wrap(610)
        layout.Add(colour_help, 0, wx.EXPAND | wx.ALL, 12)
        layout.Add(
            wx.StaticText(
                dialog,
                label="Changes are saved in preferences.json.",
            ),
            0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 12,
        )
        online = wx.CheckBox(dialog, label="Enable online module downloads")
        online.SetValue(prefs.online_module_downloads)
        online.SetToolTip("Allow Add/Remove Modules to contact MyBible and MySword.")
        online_changed = False

        def mark_online_changed(_event):
            nonlocal online_changed
            online_changed = True

        online.Bind(wx.EVT_CHECKBOX, mark_online_changed)
        modules = wx.StaticBoxSizer(wx.VERTICAL, dialog, "Modules")
        modules.Add(online, 0, wx.ALL, 6)
        add_remove = wx.Button(dialog, label="Add/Remove Modules")
        modules.Add(add_remove, 0, wx.ALL, 6)

        def open_modules(_event):
            nonlocal online_changed
            # Module operations are immediate. Apply only the network setting
            # before opening the manager, leaving display edits pending.
            current = self.session.preferences
            if online_changed or online.GetValue() != current.online_module_downloads:
                self.save_module_online_choice(online.GetValue())
            self.on_manage(None, parent=dialog)
            online.SetValue(self.session.preferences.online_module_downloads)
            online_changed = False

        add_remove.Bind(wx.EVT_BUTTON, open_modules)
        add_remove.SetToolTip("Import, download or uninstall Bible study modules")
        layout.Add(modules, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)
        layout.Add(dialog.CreateButtonSizer(wx.OK | wx.CANCEL),
                   0, wx.EXPAND | wx.ALL, 12)
        dialog.SetMinSize((680, 620))
        layout.SetSizeHints(dialog)
        dialog.Layout()
        if dialog.ShowModal() == wx.ID_OK:
            selected["show_strongs"] = show_strongs.GetValue()
            selected["show_morphology"] = show_morphology.GetValue()
            current = self.session.preferences
            if online_changed or online.GetValue() != current.online_module_downloads:
                selected["online_module_downloads"] = online.GetValue()
                selected["module_online_choice_made"] = True
            updated = replace(current, **selected)
            self.session.preferences = updated
            self.apply_display_preferences()
            try:
                self.session.preference_store.save(updated)
                self.message("Display preferences saved")
            except OSError as exc:
                self.message(f"Preferences applied but could not be saved: {exc}", error=True)
            self.render_chapter()
            self.refresh_commentary()
            self.lookup_dictionary()
            if self.current_article:
                self.on_topic_selected(None)
        dialog.Destroy()

    @staticmethod
    def _choose_preference_color(parent, key, button, selected,
                                 scheme_choice, refresh_controls) -> None:
        data = wx.ColourData()
        data.SetChooseFull(True)
        data.SetColour(wx.Colour(selected[key]))
        picker = wx.ColourDialog(parent, data)
        try:
            if picker.ShowModal() == wx.ID_OK:
                colour = picker.GetColourData().GetColour()
                if colour.IsOk():
                    selected[key] = colour.GetAsString(wx.C2S_HTML_SYNTAX).lower()
                    selected["color_scheme"] = "custom"
                    scheme_choice.SetSelection(COLOR_SCHEMES.index("custom"))
                    refresh_controls()
        finally:
            picker.Destroy()

    @staticmethod
    def _choose_preference_font(parent, key, button, selected) -> None:
        data = wx.FontData()
        data.EnableEffects(False)
        data.SetInitialFont(font_from_description(selected[key]))
        picker = wx.FontDialog(parent, data)
        try:
            if picker.ShowModal() == wx.ID_OK:
                font = picker.GetFontData().GetChosenFont()
                if font.IsOk():
                    selected[key] = font_description_from_wx(font)
                    button.SetLabel(font_button_label(selected[key]))
        finally:
            picker.Destroy()

    def _bind_events(self):
        self.main_tabs.Bind(wx.EVT_NOTEBOOK_PAGE_CHANGED, self._on_study_page_changed)
        self.study.Bind(wx.EVT_NOTEBOOK_PAGE_CHANGED, self._on_study_page_changed)
        self.bible_choice.Bind(wx.EVT_CHOICE, self.on_bible_change)
        self.parallel_choice.Bind(wx.EVT_CHOICE, self.on_parallel_choice)
        self.parallel_toggle.Bind(wx.EVT_CHECKBOX, self.on_parallel_toggle)
        self.sync_check.Bind(wx.EVT_CHECKBOX, self.on_sync_toggle)
        self.bible_book_choice.Bind(wx.EVT_CHOICE, self.on_book_selected)
        self.chapter_choice.Bind(wx.EVT_CHOICE, self.on_chapter_selected)
        self.verse_choice.Bind(wx.EVT_CHOICE, self.on_verse_selected)
        for view in (self.primary_view, self.parallel_view):
            view.Bind(stc.EVT_STC_UPDATEUI, lambda event, source=view: self.on_reader_update(event, source))
            view.Bind(stc.EVT_STC_DOUBLECLICK, lambda event, source=view: self.on_reader_click(event, source))
            view.Bind(
                stc.EVT_STC_HOTSPOT_CLICK,
                lambda event, source=view: self.on_reader_hotspot(event, source),
            )

    def message(self, text: str, *, error: bool = False) -> None:
        if error:
            wx.MessageBox(text, "WordStudy", wx.OK | wx.ICON_ERROR, self)
        else:
            self.SetStatusText(text)

    def _selected_module_key(self, choice: wx.Choice, modules: list[Module]) -> str:
        index = choice.GetSelection()
        return self.session.module_key(modules[index]) if 0 <= index < len(modules) else ""

    @staticmethod
    def _tab_name(notebook: wx.Notebook) -> str:
        index = notebook.GetSelection()
        return notebook.GetPageText(index) if index != wx.NOT_FOUND else ""

    @staticmethod
    def _select_tab(notebook: wx.Notebook, name: str) -> None:
        for index in range(notebook.GetPageCount()):
            if notebook.GetPageText(index) == name:
                notebook.SetSelection(index)
                return

    def _study_scroll(self, pane: str) -> tuple[int, int]:
        # Hidden tabs may not have laid out their content yet. Retain their
        # saved viewport until they become visible, even if we close first.
        if pane in self._pending_study_scroll:
            return self._pending_study_scroll[pane]
        if pane == "book":
            return tuple(self.article_view.GetViewStart())
        view = self.commentary_view if pane == "commentary" else self.dictionary_view
        return view.GetXOffset(), view.GetFirstVisibleLine()

    def _capture_study_position(self) -> StudyPosition:
        book_key = self._selected_module_key(self.book_choice, self.book_modules)
        book_topic = (self.current_article[1] if self.current_article and
                      self.session.module_key(self.current_article[0]) == book_key else "")
        return StudyPosition(
            book=StudyPanePosition(book_key, book_topic,
                                   self._study_scroll("book") if book_topic else (0, 0)),
            commentary=StudyPanePosition(
                self._selected_module_key(self.commentary_choice, self.commentary_modules),
                str(self._commentary_reference) if self._commentary_reference else "",
                self._study_scroll("commentary"),
            ),
            dictionary=StudyPanePosition(
                self._selected_module_key(self.dictionary_choice, self.dictionary_modules),
                self._dictionary_lookup_term, self._study_scroll("dictionary"),
            ),
            main_tab=self._tab_name(self.main_tabs),
            study_tab=self._tab_name(self.study),
        )

    def _on_study_page_changed(self, event) -> None:
        event.Skip()
        wx.CallAfter(self._apply_study_scroll)

    def _apply_study_scroll(self) -> None:
        if not self:
            return
        for pane, view in (("book", self.article_view), ("commentary", self.commentary_view),
                           ("dictionary", self.dictionary_view)):
            if pane not in self._pending_study_scroll or not view.IsShownOnScreen():
                continue
            x, y = self._pending_study_scroll.pop(pane)
            if pane == "book":
                view.Scroll(x, y)
            else:
                view.SetFirstVisibleLine(y)
                view.SetXOffset(x)

    def refresh_modules(self, *, restore: StudyPosition | None = None) -> None:
        # Keep all three study panes stable during ordinary inventory refreshes
        # (for example when changing Bible translation or importing a module).
        position = restore if restore is not None else self._capture_study_position()
        draft = self.dictionary_term.GetValue() if restore is None else None
        self._updating = True
        try:
            self.session.refresh_modules()
            bibles = self.session.library.by_kind("bbl")
            self.bible_choice.SetItems([m.label for m in bibles])
            self.parallel_choice.SetItems([m.label for m in bibles])
            if self.session.bible in bibles:
                self.bible_choice.SetSelection(bibles.index(self.session.bible))
            if self.session.parallel_bible in bibles:
                self.parallel_choice.SetSelection(bibles.index(self.session.parallel_bible))
            self.parallel_toggle.Enable(len(bibles) > 1)
            if len(bibles) < 2:
                self.parallel_toggle.SetValue(False)
            self.parallel_choice.Enable(len(bibles) > 1 and self.parallel_toggle.GetValue())
            self.sync_check.Enable(len(bibles) > 1 and self.parallel_toggle.GetValue())

            self.commentary_modules = self.session.library.by_kind("cmt")
            self.dictionary_modules = self.session.library.by_kind("dct")
            self.book_modules = self.session.library.by_kind("bok") + self.session.library.by_kind("jor")
            for choice, modules, saved in (
                (self.commentary_choice, self.commentary_modules, position.commentary),
                (self.dictionary_choice, self.dictionary_modules, position.dictionary),
                (self.book_choice, self.book_modules, position.book),
            ):
                choice.SetItems([m.label for m in modules])
                if modules:
                    index = next((i for i, module in enumerate(modules)
                                  if self.session.module_key(module) == saved.module_key), 0)
                    choice.SetSelection(index)
            if restore is not None:
                self._select_tab(self.main_tabs, position.main_tab if self.book_modules else "Bible")
                self._select_tab(self.study, position.study_tab)
            self.refresh_topics()
            if (position.book.module_key and
                    self._selected_module_key(self.book_choice, self.book_modules) == position.book.module_key and
                    position.book.item in self.topic_list.GetItems()):
                self.topic_list.SetStringSelection(position.book.item)
                self.on_topic_selected(None)
                if self.current_article:
                    self._pending_study_scroll["book"] = position.book.scroll
            self.dictionary_term.ChangeValue(position.dictionary.item)
            self.lookup_dictionary()
            if (position.dictionary.module_key and
                    self._selected_module_key(self.dictionary_choice, self.dictionary_modules) == position.dictionary.module_key):
                self._pending_study_scroll["dictionary"] = position.dictionary.scroll
            if draft is not None:
                self.dictionary_term.ChangeValue(draft)
        finally:
            self._updating = False
        self.adjust_parallel()
        self.render_chapter()
        # Commentaries always follow the Bible. Do not apply a viewport
        # belonging to a different passage even if the same module is used.
        if (position.commentary.module_key and
                self._selected_module_key(self.commentary_choice, self.commentary_modules) == position.commentary.module_key and
                position.commentary.item == str(self.session.reference)):
            self._pending_study_scroll["commentary"] = position.commentary.scroll
        wx.CallAfter(self._apply_study_scroll)

    @staticmethod
    def _set_reference_choice(choice, values, labels, current):
        if choice.GetItems() != labels:
            choice.SetItems(labels)
        choice.SetSelection(values.index(current) if current in values else wx.NOT_FOUND)
        choice.Enable(bool(values))

    def refresh_reference_choices(self) -> None:
        """Use actual module contents, including sparse chapters and verses."""
        bible = self.session.bible
        ref = self.session.reference
        previous = self._updating
        self._updating = True
        try:
            self.book_numbers = self.session.library.books(bible) if bible else []
            self.chapter_numbers = (
                self.session.library.chapters(bible, ref.book)
                if bible and ref.book in self.book_numbers else []
            )
            self.verse_numbers = [
                number for number, _line in self._verse_lines.get(self.primary_view, [])
            ] if bible else []
            self._set_reference_choice(
                self.bible_book_choice, self.book_numbers,
                [BOOKS[number - 1] for number in self.book_numbers], ref.book,
            )
            self._set_reference_choice(
                self.chapter_choice, self.chapter_numbers,
                [str(number) for number in self.chapter_numbers], ref.chapter,
            )
            self._set_reference_choice(
                self.verse_choice, self.verse_numbers,
                [str(number) for number in self.verse_numbers], ref.verse,
            )
            self.chapter_title.SetLabel(
                f"{ref}  ·  {bible.label}" if bible else
                "Add a Bible module in Preferences to start"
            )
        finally:
            self._updating = previous

    def scroll_to_reference(self) -> None:
        """Reveal the selected verse in each visible translation."""
        previous = self._sync_guard
        self._sync_guard = True
        try:
            for view in (self.primary_view, self.parallel_view):
                if view is self.parallel_view and not self.reader_split.IsSplit():
                    continue
                lines = self._verse_lines.get(view, [])
                if not lines:
                    continue
                verse = self.session.reference.verse
                line = min(lines, key=lambda item: abs(item[0] - verse))[1]
                view.GotoLine(line)
                view.SetFirstVisibleLine(view.VisibleFromDocLine(line))
        finally:
            self._sync_guard = previous
        self._remember_reading_anchor()

    def _remember_reading_anchor(self) -> None:
        # Record the actual viewport after an explicit selection. Scintilla can
        # clamp a jump near the end of the chapter, especially in short chapters.
        self._reading_anchor_line = self.primary_view.DocLineFromVisible(
            self.primary_view.GetFirstVisibleLine())

    def reading_resume_reference(self) -> Reference:
        """Resume at the selected verse, or the first visible verse after scrolling."""
        ref = self.session.reference
        lines = self._verse_lines.get(self.primary_view, [])
        if not lines:
            return ref
        top = self.primary_view.DocLineFromVisible(self.primary_view.GetFirstVisibleLine())
        if self._reading_anchor_line is None or top == self._reading_anchor_line:
            return ref
        verse = next((number for number, line in reversed(lines) if line <= top), lines[0][0])
        return Reference(ref.book, ref.chapter, verse)

    def navigate(self, ref: Reference | str) -> None:
        try:
            self.save_note()
            self.session.navigate(ref)
            self.main_tabs.SetSelection(0)  # References always open in the Bible tab.
            self.render_chapter()
        except (ValueError, ModuleError, sqlite3.DatabaseError) as exc:
            self.message(str(exc), error=True)

    def render_chapter(self) -> None:
        ref = self.session.reference
        bible = self.session.bible
        for view, module, parallel in (
            (self.primary_view, bible, False),
            (self.parallel_view, self.session.parallel_bible, True),
        ):
            parts: list[tuple[str, int]] = []
            lines: list[tuple[int, int]] = []
            links: list[tuple[int, int, str]] = []
            byte_offset = 0
            if module is not None and (not parallel or self.parallel_toggle.GetValue()):
                heading = module.label + "\n\n"
                parts.append((heading, STYLE_BOLD))
                byte_offset += len(heading.encode("utf-8"))
                for verse in self.session.verses(parallel=parallel):
                    line = 2 + len(lines)
                    lines.append((verse.ref.verse, line))
                    verse_number = f"{verse.ref.verse}  "
                    parts.append((verse_number, STYLE_NUMBER))
                    byte_offset += len(verse_number.encode("utf-8"))
                    verse_parts = segments_from_markup(
                        verse.raw, module, bible=True, book=ref.book,
                        preferences=self.session.preferences,
                        link_ranges=links, start_offset=byte_offset,
                        single_line=True,
                    )
                    parts.extend(verse_parts)
                    byte_offset += sum(len(text.encode("utf-8")) for text, _style in verse_parts)
                    parts.append(("\n", STYLE_TEXT))
                    byte_offset += 1
            else:
                message = ("Choose another Bible translation to enable parallel reading." if parallel
                           else "Open Preferences → Add/Remove Modules to add a Bible.")
                parts.append((message, STYLE_TEXT))
            render_segments(view, parts)
            self._verse_lines[view] = lines
            self._link_ranges[view] = links
        self.refresh_reference_choices()
        self.scroll_to_reference()
        self.refresh_commentary()
        self.refresh_note()
        if self.sync_check.GetValue() and self.parallel_toggle.GetValue():
            wx.CallAfter(self.align_parallel, self.primary_view)
        self.message(str(ref) if bible else "No Bible installed")

    def on_bible_change(self, event) -> None:
        if self._updating:
            return
        choices = self.session.library.by_kind("bbl")
        selected = self.bible_choice.GetSelection()
        if 0 <= selected < len(choices):
            self.save_note()
            self.session.set_bible(choices[selected])
            self.refresh_modules()

    def on_parallel_choice(self, event) -> None:
        if self._updating:
            return
        choices = self.session.library.by_kind("bbl")
        selected = self.parallel_choice.GetSelection()
        if 0 <= selected < len(choices):
            self.session.set_parallel(choices[selected])
            self.render_chapter()

    def adjust_parallel(self) -> None:
        enabled = self.parallel_toggle.GetValue() and self.session.parallel_bible is not None
        if enabled and not self.reader_split.IsSplit():
            self.parallel_view.Show()
            self.reader_split.SplitVertically(self.primary_view, self.parallel_view)
        elif not enabled and self.reader_split.IsSplit():
            self.reader_split.Unsplit(self.parallel_view)
            self.parallel_view.Hide()
        elif not enabled:
            self.parallel_view.Hide()
        self.parallel_choice.Enable(enabled)
        self.sync_check.Enable(enabled)

    def on_parallel_toggle(self, event) -> None:
        self.adjust_parallel()
        self.render_chapter()

    def on_sync_toggle(self, event) -> None:
        if self.sync_check.GetValue():
            self.align_parallel(self.primary_view)

    def on_reader_update(self, event, source: stc.StyledTextCtrl) -> None:
        event.Skip()
        if (self._sync_guard or not self.sync_check.GetValue() or
                not self.parallel_toggle.GetValue() or not self.reader_split.IsSplit()):
            return
        if event.GetUpdated() & stc.STC_UPDATE_V_SCROLL:
            wx.CallAfter(self.align_parallel, source)

    def align_parallel(self, source: stc.StyledTextCtrl) -> None:
        if (self._sync_guard or not self.sync_check.GetValue() or
                not self.reader_split.IsSplit()):
            return
        target = self.parallel_view if source is self.primary_view else self.primary_view
        source_lines = self._verse_lines.get(source, [])
        target_lines = self._verse_lines.get(target, [])
        if not source_lines or not target_lines:
            return
        doc_line = source.DocLineFromVisible(source.GetFirstVisibleLine())
        verse = source_lines[0][0]
        for number, line in source_lines:
            if line > doc_line:
                break
            verse = number
        # Missing/combined verses: nearest verse in target translation.
        number, target_line = min(target_lines, key=lambda item: abs(item[0] - verse))
        visible = target.VisibleFromDocLine(target_line)
        if target.GetFirstVisibleLine() == visible:
            return
        self._sync_guard = True
        try:
            target.SetFirstVisibleLine(visible)
        finally:
            self._sync_guard = False

    def on_reader_click(self, event, source: stc.StyledTextCtrl) -> None:
        line = source.LineFromPosition(source.GetCurrentPos())
        lines = self._verse_lines.get(source, [])
        verse = next((number for number, start in reversed(lines) if start <= line), None)
        if verse is not None and verse != self.session.reference.verse:
            self.save_note()
            self.session.reference = Reference(
                self.session.reference.book, self.session.reference.chapter, verse)
            self.refresh_reference_choices()
            self.refresh_note()
            self.refresh_commentary()
        if verse is not None:
            self._remember_reading_anchor()
        event.Skip()

    def on_reader_hotspot(self, event, source: stc.StyledTextCtrl) -> None:
        """Open Strong's or morphology links in the Dictionary study tab."""
        position = event.GetPosition()
        target = next(
            (link for start, end, link in self._link_ranges.get(source, [])
             if start <= position < end),
            None,
        )
        if target and target.startswith("s") and len(target) > 2 and target[1] in ("G", "H"):
            self.open_dictionary_term(target[1:])
        elif target and target.startswith("m") and len(target) > 1:
            self.open_dictionary_term(target[1:])
        event.Skip()

    def open_dictionary_term(self, term: str) -> None:
        """Show the selected dictionary and look up a clicked Strong's/morph code."""
        term = term.strip()
        if not term:
            return
        if self.dictionary_modules and self.dictionary_choice.GetSelection() < 0:
            self.dictionary_choice.SetSelection(0)
        self.dictionary_term.ChangeValue(term)
        self.study.SetSelection(1)  # Dictionary
        self.dictionary_term.SetFocus()
        self.lookup_dictionary()

    def _navigate_chapter_start(self, book: int, chapter: int) -> None:
        # Some modules contain only a subset of verses, not necessarily verse 1.
        try:
            verses = self.session.library.verses(self.session.bible, book, chapter)
            self.navigate(Reference(book, chapter, verses[0].ref.verse if verses else 1))
        except (ValueError, ModuleError, sqlite3.DatabaseError) as exc:
            self.message(str(exc), error=True)
            self.refresh_reference_choices()

    def on_book_selected(self, event) -> None:
        if self._updating or not self.session.bible:
            return
        index = self.bible_book_choice.GetSelection()
        if 0 <= index < len(self.book_numbers):
            book = self.book_numbers[index]
            chapters = self.session.library.chapters(self.session.bible, book)
            if chapters:
                self._navigate_chapter_start(book, chapters[0])

    def on_chapter_selected(self, event) -> None:
        if self._updating or not self.session.bible:
            return
        index = self.chapter_choice.GetSelection()
        if 0 <= index < len(self.chapter_numbers):
            self._navigate_chapter_start(self.session.reference.book, self.chapter_numbers[index])

    def on_verse_selected(self, event) -> None:
        if self._updating or not self.session.bible:
            return
        index = self.verse_choice.GetSelection()
        if 0 <= index < len(self.verse_numbers):
            self.save_note()
            ref = self.session.reference
            self.session.reference = Reference(ref.book, ref.chapter, self.verse_numbers[index])
            self.refresh_reference_choices()
            self.scroll_to_reference()
            self.refresh_commentary()
            self.refresh_note()
            self.message(str(self.session.reference))

    def refresh_commentary(self) -> None:
        self._pending_study_scroll.pop("commentary", None)
        self._commentary_reference = self.session.reference
        index = self.commentary_choice.GetSelection()
        parts = []
        if 0 <= index < len(self.commentary_modules):
            module = self.commentary_modules[index]
            try:
                for hit in self.session.library.commentaries(module, self.session.reference):
                    parts.append((hit.title + "\n", STYLE_BOLD))
                    parts.extend(segments_from_markup(hit.raw))
                    parts.append(("\n\n", STYLE_TEXT))
            except (ModuleError, sqlite3.DatabaseError) as exc:
                parts.append((str(exc), STYLE_TEXT))
        render_segments(self.commentary_view, parts or [("No commentary available for this reference.", STYLE_TEXT)])

    def lookup_dictionary(self) -> None:
        self._pending_study_scroll.pop("dictionary", None)
        index = self.dictionary_choice.GetSelection()
        term = self.dictionary_term.GetValue().strip()
        self._dictionary_lookup_term = term
        parts = []
        if not self.dictionary_modules:
            parts.append(("Import a dictionary module to look up Strong's numbers and morphology codes.", STYLE_TEXT))
        elif 0 <= index < len(self.dictionary_modules) and term:
            try:
                for hit in self.session.library.dictionary(self.dictionary_modules[index], term):
                    parts.append((hit.title + "\n", STYLE_BOLD))
                    parts.extend(segments_from_markup(hit.raw))
                    parts.append(("\n\n", STYLE_TEXT))
                if not parts:
                    parts.append((f"No dictionary entry for “{term}”.", STYLE_TEXT))
            except (ModuleError, sqlite3.DatabaseError) as exc:
                parts.append((str(exc), STYLE_TEXT))
        else:
            parts.append(("Enter a word or Strong's number to look up.", STYLE_TEXT))
        render_segments(self.dictionary_view, parts)

    def on_book_module(self, event) -> None:
        self.refresh_topics()

    def refresh_topics(self) -> None:
        self._pending_study_scroll.pop("book", None)
        index = self.book_choice.GetSelection()
        self.current_article = None
        self.article_image_names = []
        self.article_images.SetItems([])
        topics = []
        if 0 <= index < len(self.book_modules):
            try:
                topics = self.session.library.topics(self.book_modules[index])
            except (ModuleError, sqlite3.DatabaseError) as exc:
                self.message(str(exc), error=True)
        self.topic_list.SetItems(topics)
        self.article_view.show_message("Select a book or map topic.")

    def on_topic_selected(self, event) -> None:
        self._pending_study_scroll.pop("book", None)
        index = self.book_choice.GetSelection()
        if not 0 <= index < len(self.book_modules):
            return
        topic = self.topic_list.GetStringSelection()
        if not topic:
            return
        module = self.book_modules[index]
        try:
            article = self.session.library.article(module, topic)
            self.current_article = (module, topic)
            raw = article or ""
            self.article_view.show_article(
                topic, styled_spans(raw),
                lambda filename: self.session.library.resource(module, filename),
            )
            self.article_image_names = list(dict.fromkeys(
                span.image for span in styled_spans(raw) if span.image))
            self.article_images.SetItems(self.article_image_names)
            if self.article_image_names:
                self.article_images.SetSelection(0)
        except (ModuleError, sqlite3.DatabaseError) as exc:
            self.message(str(exc), error=True)

    def on_open_image(self, event) -> None:
        if not self.current_article:
            return
        name = self.article_images.GetStringSelection()
        if not name:
            return
        module, topic = self.current_article
        try:
            blob = self.session.library.resource(module, name)
            if not blob:
                raise ValueError("The selected image is unavailable.")
            dialog = MapWindow(self, name, blob)
            dialog.ShowModal()
            dialog.Destroy()
        except (ValueError, ModuleError, sqlite3.DatabaseError) as exc:
            self.message(str(exc), error=True)

    def refresh_note(self) -> None:
        self._note_ref = self.session.reference
        self.note_label.SetLabel(f"Notes: {self.session.reference}")
        self.notes_edit.ChangeValue(self.session.get_note())
        starred = self.session.userdata.has_bookmark(self.session.reference)
        self.bookmark_button.SetLabel("★ Bookmarked" if starred else "☆ Bookmark")
        refs = self.session.userdata.bookmarks()
        self.bookmark_refs = refs
        self.bookmark_list.SetItems([str(ref) for ref in refs])

    def save_note(self) -> None:
        if self._note_ref is not None:
            text = self.notes_edit.GetValue()
            if self.session.userdata.get_note(self._note_ref) != text:
                self.session.save_note(text, self._note_ref)

    def on_bookmark(self, event) -> None:
        self.session.toggle_bookmark()
        self.refresh_note()

    def on_bookmark_open(self, event) -> None:
        index = self.bookmark_list.GetSelection()
        if 0 <= index < len(self.bookmark_refs):
            self.navigate(self.bookmark_refs[index])

    def on_search(self, event) -> None:
        term = self.search_entry.GetValue().strip()
        if not term:
            return
        try:
            self.search_hits = (self.session.library.search_bible(self.session.bible, term)
                                if self.search_scope.GetSelection() == 0 and self.session.bible
                                else self.session.library.search_library(term))
            self.search_list.SetItems([
                f"{hit.module.abbreviation}: {hit.title} — "
                f"{plain_text(hit.raw, bible=hit.module.kind == 'bbl', format=hit.module.format)[:110]}"
                for hit in self.search_hits
            ])
            self.message(f"{len(self.search_hits)} search result(s)")
        except (ModuleError, sqlite3.DatabaseError) as exc:
            self.message(str(exc), error=True)

    def on_search_open(self, event) -> None:
        index = self.search_list.GetSelection()
        if 0 <= index < len(self.search_hits):
            hit = self.search_hits[index]
            if hit.ref and self.session.bible:
                self.navigate(hit.ref)
            else:
                wx.MessageBox(plain_text(hit.raw), hit.title, wx.OK, self)

    def save_module_online_choice(self, allowed: bool) -> None:
        self.session.preferences = replace(
            self.session.preferences, online_module_downloads=allowed,
            module_online_choice_made=True,
        )
        try:
            self.session.preference_store.save(self.session.preferences)
        except OSError as exc:
            self.message(f"Could not save online preference: {exc}", error=True)

    def module_online_allowed(self, parent=None) -> bool:
        """Ask once, before the manager is allowed to make any requests."""
        prefs = self.session.preferences
        if not prefs.module_online_choice_made:
            with wx.MessageDialog(
                parent if parent is not None else self,
                "Go online to browse and download MyBible and MySword modules? "
                "You can stay offline and still import or uninstall local modules. "
                "Change this choice later in Preferences.",
                "Module manager: online or offline",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
            ) as prompt:
                prompt.SetYesNoLabels("Go online", "Stay offline")
                answer = prompt.ShowModal()
            if answer not in (wx.ID_YES, wx.ID_NO):
                return False
            self.save_module_online_choice(answer == wx.ID_YES)
        return self.session.preferences.online_module_downloads

    def on_manage(self, event, *, parent=None) -> None:
        self.save_note()
        owner = parent if parent is not None else self
        online = self.module_online_allowed(owner)
        with ModuleManagerDialog(owner, self.session.library, online=online) as dialog:
            dialog.start()
            dialog.ShowModal()
            changed = dialog.changed
        if changed:
            self.refresh_modules()

    def on_close(self, event) -> None:
        try:
            try:
                self.save_note()
            finally:
                try:
                    self.session.save_reading_position(self.reading_resume_reference())
                finally:
                    self.session.userdata.save_study_position(self._capture_study_position())
        except (OSError, sqlite3.DatabaseError) as exc:
            self.message(f"Could not save reading session: {exc}", error=True)
        finally:
            event.Skip()


class MapWindow(wx.Dialog):
    """Small native map-image preview with the existing fit/100%/± behavior."""

    def __init__(self, parent: wx.Window, title: str, data: bytes):
        super().__init__(parent, title=title, size=(760, 570),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        import io
        wx.InitAllImageHandlers()
        self.image = wx.Image(io.BytesIO(data), wx.BITMAP_TYPE_ANY)
        if not self.image.IsOk():
            raise ValueError("Cannot decode image")
        self.scale: float | None = None
        self.scrolled = wx.ScrolledWindow(self, style=wx.HSCROLL | wx.VSCROLL)
        self.scrolled.SetScrollRate(10, 10)
        self.bitmap = wx.StaticBitmap(self.scrolled)
        self.scrolled.SetSizer(wx.BoxSizer(wx.VERTICAL))
        self.scrolled.GetSizer().Add(self.bitmap, 0)
        layout = wx.BoxSizer(wx.VERTICAL)
        self.SetSizer(layout)
        toolbar = wx.BoxSizer(wx.HORIZONTAL)
        layout.Add(toolbar, 0, wx.ALL, 6)
        for title, handler in (
            ("Fit", lambda: self.set_scale(None)),
            ("100%", lambda: self.set_scale(1.0)),
            ("−", lambda: self.step_scale(.8)),
            ("+", lambda: self.step_scale(1.25)),
        ):
            button = wx.Button(self, label=title)
            button.Bind(wx.EVT_BUTTON, lambda evt, fn=handler: fn())
            toolbar.Add(button, 0, wx.RIGHT, 4)
        layout.Add(self.scrolled, 1, wx.EXPAND)
        self.scrolled.Bind(wx.EVT_SIZE, self.on_resize)
        wx.CallAfter(self.render_image)

    def on_resize(self, event) -> None:
        event.Skip()
        if self.scale is None:
            wx.CallAfter(self.render_image)

    def step_scale(self, factor: float) -> None:
        if self.scale is None:
            self.scale = min(1.0, max(0.1,
                (self.scrolled.GetClientSize().width - 20) / self.image.GetWidth(),
                (self.scrolled.GetClientSize().height - 20) / self.image.GetHeight()))
        self.set_scale(max(.1, min(4.0, self.scale * factor)))

    def set_scale(self, scale: float | None) -> None:
        self.scale = scale
        self.render_image()

    def render_image(self) -> None:
        if not self or not self.image.IsOk():
            return
        width, height = self.scrolled.GetClientSize()
        scale = self.scale if self.scale is not None else min(
            1.0, max(1, width - 20) / self.image.GetWidth(),
            max(1, height - 20) / self.image.GetHeight())
        image = self.image.Scale(
            max(1, round(self.image.GetWidth() * scale)),
            max(1, round(self.image.GetHeight() * scale)),
            wx.IMAGE_QUALITY_HIGH)
        self.bitmap.SetBitmap(wx.Bitmap(image))
        self.scrolled.GetSizer().Layout()
        self.scrolled.FitInside()


def main() -> int:
    import sys
    app = wx.App(False)
    frame = WordStudyWxFrame()
    if "--check-runtime" in sys.argv:
        # Display-backed smoke test for the central Bible/Books tab layout.
        app.Yield()
        assert [frame.main_tabs.GetPageText(i) for i in range(frame.main_tabs.GetPageCount())] == [
            "Bible", "Books / Maps"
        ]
        assert "Books / Maps" not in [
            frame.study.GetPageText(i) for i in range(frame.study.GetPageCount())
        ]
        # The Genesis–Revelation navigation must be parented inside the
        # Bible page so it disappears entirely when viewing Books / Maps.
        for choice in (frame.bible_book_choice, frame.chapter_choice, frame.verse_choice):
            assert isinstance(choice, wx.Choice)
            assert choice.GetParent() is frame.bible_page
        assert frame.reader_split.GetParent().GetParent() is frame.bible_page
        assert not wx.FindWindowByLabel("Manage", frame)
        assert not wx.FindWindowByLabel("Add/Remove Modules", frame)
        assert not wx.FindWindowByLabel("Go", frame)
        assert not wx.FindWindowByLabel("◀", frame)
        assert not wx.FindWindowByLabel("▶", frame)
        toolbar = frame.preferences_button.GetContainingSizer()
        assert toolbar.GetItem(frame.preferences_button).GetWindow() is frame.preferences_button
        assert toolbar.GetItem(len(toolbar.GetChildren()) - 2).IsSpacer()
        assert toolbar.GetItem(len(toolbar.GetChildren()) - 2).GetProportion() == 1
        assert frame.preferences_button.GetRect().GetRight() >= (
            frame.preferences_button.GetParent().GetClientSize().width - 12
        )
        assert frame.book_choice.GetParent() is frame.main_tabs.GetPage(1)
        # Dictionary selector occupies its own row above the search input.
        assert frame.dictionary_term.GetPosition().y > frame.dictionary_choice.GetPosition().y
        assert not frame.parallel_toggle.GetValue()
        assert not frame.reader_split.IsSplit()
        assert not frame.parallel_view.IsShown()
        assert isinstance(frame.article_view, BookArticleView)
        assert frame.primary_view.StyleGetSize(STYLE_TEXT) == 15
        assert frame.commentary_view.StyleGetSize(STYLE_TEXT) == 15
        assert frame.notes_edit.GetFont().GetPointSize() == 13
        assert frame.chapter_title.GetFont().GetPointSize() == 17
        assert font_from_description("DejaVu Sans Bold 19").GetPointSize() == 19
        assert font_from_description("DejaVu Sans Bold 19").GetWeight() >= wx.FONTWEIGHT_BOLD
        original_fonts = replace(frame.session.preferences)

        # Exercise the toolbar buttons, including the hidden parallel reader.
        from unittest.mock import patch
        def click_zoom(button):
            event = wx.CommandEvent(wx.EVT_BUTTON.typeId, button.GetId())
            event.SetEventObject(button)
            button.GetEventHandler().ProcessEvent(event)

        frame.notes_edit.ChangeValue("Unsaved note")
        original_html = frame.article_view._article_html
        with patch.object(frame.article_view, "set_display_font",
                          wraps=frame.article_view.set_display_font) as set_font:
            click_zoom(frame.zoom_in_button)
            assert frame._text_zoom == 1
            for view in (frame.primary_view, frame.parallel_view,
                         frame.commentary_view, frame.dictionary_view):
                assert view.StyleGetSize(STYLE_TEXT) == 16
                assert view.StyleGetSize(STYLE_LINK) == 16
            assert frame.notes_edit.GetFont().GetPointSize() == 14
            assert frame.notes_edit.GetValue() == "Unsaved note"
            assert frame.chapter_title.GetFont().GetPointSize() == 17
            assert set_font.call_args.args[0].GetPointSize() == 16
            assert frame.article_view._article_html == original_html
            assert frame.session.preferences == original_fonts
            click_zoom(frame.zoom_out_button)
            assert frame._text_zoom == 0
            assert frame.primary_view.StyleGetSize(STYLE_TEXT) == 15
            assert frame.notes_edit.GetFont().GetPointSize() == 13
        frame.refresh_note()

        frame.session.preferences = replace(
            original_fonts,
            bible_font="DejaVu Sans 19",
            study_font="DejaVu Sans 12",
            notes_font="DejaVu Sans 14",
            title_font="DejaVu Sans Bold 20",
        )
        frame.apply_display_preferences()
        assert frame.primary_view.StyleGetSize(STYLE_TEXT) == 19
        assert frame.commentary_view.StyleGetSize(STYLE_TEXT) == 12
        assert frame.notes_edit.GetFont().GetPointSize() == 14
        assert frame.chapter_title.GetFont().GetPointSize() == 20
        frame.session.preferences = original_fonts
        frame.apply_display_preferences()

        # Solarized presets and custom colors reach every reader backend,
        # including the wxHTML book/article view.
        frame.session.preferences = replace(
            original_fonts, color_scheme="solarized-dark"
        )
        frame.apply_display_preferences()
        assert frame.primary_view.GetBackgroundColour().GetAsString(
            wx.C2S_HTML_SYNTAX
        ).lower() == "#002b36"
        assert frame.primary_view.GetForegroundColour().GetAsString(
            wx.C2S_HTML_SYNTAX
        ).lower() == "#eee8d5"
        frame.article_view.show_message("Solarized dark preview")
        assert 'bgcolor="#002b36"' in frame.article_view._article_html
        assert 'text="#eee8d5"' in frame.article_view._article_html

        frame.session.preferences = replace(
            original_fonts, color_scheme="solarized-light"
        )
        frame.apply_display_preferences()
        assert frame.primary_view.GetBackgroundColour().GetAsString(
            wx.C2S_HTML_SYNTAX
        ).lower() == "#fdf6e3"
        assert frame.primary_view.GetForegroundColour().GetAsString(
            wx.C2S_HTML_SYNTAX
        ).lower() == "#333333"
        frame.article_view.show_message("Solarized light preview")
        assert 'bgcolor="#fdf6e3"' in frame.article_view._article_html
        assert 'text="#333333"' in frame.article_view._article_html

        frame.session.preferences = replace(
            original_fonts, color_scheme="custom",
            custom_background="#123456", custom_text="#abcdef",
        )
        frame.apply_display_preferences()
        assert frame.primary_view.GetBackgroundColour().GetAsString(
            wx.C2S_HTML_SYNTAX
        ).lower() == "#123456"
        assert frame.notes_edit.GetBackgroundColour().GetAsString(
            wx.C2S_HTML_SYNTAX
        ).lower() == "#123456"
        frame.article_view.show_message("Custom color preview")
        assert 'bgcolor="#123456"' in frame.article_view._article_html
        assert 'text="#abcdef"' in frame.article_view._article_html
        frame.session.preferences = original_fonts
        frame.apply_display_preferences()

        # Strong's and morphology tags must remain real Scintilla hotspots
        # with UTF-8 byte ranges and open the matching dictionary term.
        from types import SimpleNamespace
        test_preferences = SimpleNamespace(
            show_strongs=True, show_morphology=True, words_of_christ_red=True
        )
        link_cases = (
            ("mybible", 43, "<S>2258</S><m>V-IXI-3S</m>",
             ["sG2258", "mV-IXI-3S"]),
            ("mybible", 1, "<S>123</S><m>N-NSM</m>",
             ["sH123", "mN-NSM"]),
            ("mysword", 43, "<WG2258><WTV-IXI-3S>",
             ["sG2258", "mV-IXI-3S"]),
        )
        # Each display option is independent: hiding one tag type must leave
        # the other visible and clickable for both module formats.
        for fmt, book, raw_markup, expected_links in link_cases:
            strong_link, morph_link = expected_links
            for options, remaining in (
                ({"show_strongs": False, "show_morphology": True}, morph_link),
                ({"show_strongs": True, "show_morphology": False}, strong_link),
            ):
                filtered_preferences = SimpleNamespace(
                    **options, words_of_christ_red=True
                )
                filtered_ranges = []
                filtered_parts = segments_from_markup(
                    raw_markup, SimpleNamespace(format=fmt), bible=True,
                    book=book, preferences=filtered_preferences,
                    link_ranges=filtered_ranges,
                )
                assert [target for _start, _end, target in filtered_ranges] == [remaining]

        class _HotspotEvent:
            def __init__(self, position):
                self.position = position
            def GetPosition(self):
                return self.position
            def Skip(self):
                pass

        for fmt, book, raw_markup, expected_links in link_cases:
            ranges = []
            segments = segments_from_markup(
                raw_markup, SimpleNamespace(format=fmt), bible=True,
                book=book, preferences=test_preferences, link_ranges=ranges,
            )
            assert [target for _start, _end, target in ranges] == expected_links
            render_segments(frame.primary_view, segments)
            frame._link_ranges[frame.primary_view] = ranges
            for start, _end, target in ranges:
                assert frame.primary_view.GetStyleAt(start) == STYLE_LINK
                frame.on_reader_hotspot(_HotspotEvent(start), frame.primary_view)
                assert frame.dictionary_term.GetValue() == target[1:]
                assert frame.study.GetSelection() == 1

        frame.study.SetSelection(0)

        # The offline manager must not call either catalog, even if a handler
        # is invoked directly. Online browsing uses mocked catalog responses.
        from unittest.mock import patch
        from .module_downloader import CatalogModule
        from .mysword_downloader import MySwordEntry
        from . import wx_module_manager as manager_module

        # The first-use prompt persists either answer and is not repeated.
        saved_preferences = frame.session.preferences
        for answer, allowed in ((wx.ID_NO, False), (wx.ID_YES, True)):
            frame.session.preferences = replace(
                saved_preferences, online_module_downloads=False,
                module_online_choice_made=False,
            )
            with patch.object(wx, "MessageDialog") as prompt:
                prompt.return_value.__enter__.return_value.ShowModal.return_value = answer
                assert frame.module_online_allowed() is allowed
                assert frame.module_online_allowed() is allowed
                prompt.assert_called_once()
                persisted = frame.session.preference_store.load()
                assert persisted.module_online_choice_made
                assert persisted.online_module_downloads is allowed
        frame.session.preferences = saved_preferences
        frame.session.preference_store.save(saved_preferences)

        with patch.object(manager_module, "fetch_catalog") as myb, \
                patch.object(manager_module, "fetch_mysword_catalog") as mys:
            with ModuleManagerDialog(frame, frame.session.library, online=False) as manager:
                manager.start()
                manager.refresh_mybible()
                manager.refresh_mysword()
                assert manager.tabs.GetPageCount() == 3
                assert manager.import_button.IsEnabled()
                assert not manager.registry_refresh.IsEnabled()
                assert not manager.mysword_browse.IsEnabled()
                myb.assert_not_called()
                mys.assert_not_called()

            myb.return_value = [CatalogModule("Demo", "Demo Bible", "en",
                "Demo", "Bible", "", "", ("https://example.invalid/demo",))]
            mys.return_value = ([MySwordEntry("Demo", "English", "Bible",
                "demo.bbl.mybible.gz", "https://example.invalid/demo")], [])
            with ModuleManagerDialog(frame, frame.session.library, online=True) as manager:
                # Run the same work and completion callbacks synchronously
                # for a deterministic display-backed smoke test.
                def immediate_job(message, work, done, *, network=False):
                    assert not network or manager.online
                    done(work())
                manager._job = immediate_job
                manager.start()
                myb.assert_called_once()
                mys.assert_not_called()
                manager.mybible_language.SetSelection(0)
                manager.filter_mybible()
                assert manager.mybible_view.GetItemCount() == 1
                manager.refresh_mysword()
                mys.assert_called_once_with("bibles", "English")
                assert manager.mysword_view.GetItemCount() == 1
                manager.mysword_kind.SetSelection(1)
                manager.mysword_selection_changed()
                assert manager.mysword_view.GetItemCount() == 0

        # Exercise the real background worker and local import/uninstall path
        # in offline mode, with a disposable SQLite module and no network.
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from time import monotonic, sleep
        from .modules import Library

        with TemporaryDirectory() as directory:
            root = Path(directory)
            library = Library(root / "library")
            sample = root / "sample.bbl.mybible"
            with sqlite3.connect(sample) as conn:
                conn.execute("CREATE TABLE Bible (Book INTEGER, Chapter INTEGER, Verse INTEGER, Scripture TEXT)")
                conn.execute("INSERT INTO Bible VALUES (43, 3, 16, 'Test verse')")
            with ModuleManagerDialog(frame, library, online=False) as manager:
                manager.start()
                manager._install_many([str(sample)], library.import_file, str, network=False)
                deadline = monotonic() + 10
                while manager.busy and monotonic() < deadline:
                    app.Yield()
                    sleep(0.01)
                assert not manager.busy
                assert manager.changed
                assert manager.installed_view.GetItemCount() == 1
                manager.installed_view.Select(0)
                with patch.object(wx, "MessageBox", return_value=wx.YES):
                    manager.uninstall_selected()
                assert manager.installed_view.GetItemCount() == 0
                assert not library.installed
                assert sample.exists()

        # Test cascading navigation with a sparse real Bible module.
        original_session = frame.session
        with TemporaryDirectory() as directory:
            root = Path(directory)
            library = Library(root / "library")
            sample = root / "navigation.bbl.mybible"
            with sqlite3.connect(sample) as conn:
                conn.execute("CREATE TABLE Bible (Book INTEGER, Chapter INTEGER, Verse INTEGER, Scripture TEXT)")
                conn.executemany("INSERT INTO Bible VALUES (?, ?, ?, ?)", [
                    (1, 1, 1, "First"), (1, 1, 3, "Third"),
                    (1, 4, 5, "Sparse chapter"), (43, 3, 16, "John"),
                    (43, 3, 18, "Another verse"),
                ] + [(43, 4, n, f"Verse {n}") for n in range(1, 101)])
            library.import_file(sample)
            frame.session = ReaderSession(library)
            frame.refresh_modules()
            assert frame.bible_book_choice.GetItems() == ["Genesis", "John"]
            assert frame.bible_book_choice.GetStringSelection() == "John"
            assert frame.chapter_choice.GetItems() == ["3", "4"]
            assert frame.verse_choice.GetItems() == ["16", "18"]
            frame.verse_choice.SetSelection(1)
            frame.on_verse_selected(None)
            assert frame.session.reference == Reference(43, 3, 18)
            assert frame.primary_view.GetCurrentLine() == 3
            assert frame.chapter_title.GetLabel().startswith(str(Reference(43, 3, 18)))
            frame.bible_book_choice.SetSelection(0)
            frame.on_book_selected(None)
            assert frame.session.reference == Reference(1, 1, 1)
            assert frame.chapter_choice.GetItems() == ["1", "4"]
            assert frame.verse_choice.GetItems() == ["1", "3"]
            frame.chapter_choice.SetSelection(1)
            frame.on_chapter_selected(None)
            assert frame.session.reference == Reference(1, 4, 5)
            assert frame.verse_choice.GetStringSelection() == "5"
            frame.navigate("John 3:16")
            assert frame.bible_book_choice.GetStringSelection() == "John"
            assert frame.verse_choice.GetStringSelection() == "16"
            frame.primary_view.GotoLine(3)
            frame.on_reader_click(SimpleNamespace(Skip=lambda: None), frame.primary_view)
            assert frame.verse_choice.GetStringSelection() == "18"
            assert frame.session.reference == Reference(43, 3, 18)
            # Close/reopen at an explicitly selected verse, including a short chapter.
            frame.on_close(SimpleNamespace(Skip=lambda: None))
            frame.session = ReaderSession(Library(library.data_dir))
            frame.refresh_modules()
            assert frame.session.reference == Reference(43, 3, 18)
            assert frame.verse_choice.GetStringSelection() == "18"

            # Scrolling without selecting another verse also resumes the viewport.
            frame.navigate("John 4:1")
            app.Yield()
            line = dict(frame._verse_lines[frame.primary_view])[50]
            frame.primary_view.SetFirstVisibleLine(frame.primary_view.VisibleFromDocLine(line))
            app.Yield()
            assert frame.reading_resume_reference() == Reference(43, 4, 50)
            frame.on_close(SimpleNamespace(Skip=lambda: None))
            frame.session = ReaderSession(Library(library.data_dir))
            frame.refresh_modules()
            assert frame.session.reference == Reference(43, 4, 50)
            assert frame.verse_choice.GetStringSelection() == "50"
            library.uninstall_module(library.installed[0])
            frame.refresh_modules()
            for choice in (frame.bible_book_choice, frame.chapter_choice, frame.verse_choice):
                assert not choice.IsEnabled()
                assert not choice.GetItems()
            frame.session = original_session
            frame.refresh_modules()

        # Use two real windows and separate fixture modules to verify startup
        # restores all study panes, including a previously hidden commentary.
        with TemporaryDirectory() as directory:
            root = Path(directory)
            library = Library(root / "library")
            bible = root / "study.bbl.mybible"
            with sqlite3.connect(bible) as conn:
                conn.execute("CREATE TABLE Bible (Book INTEGER, Chapter INTEGER, Verse INTEGER, Scripture TEXT)")
                conn.execute("INSERT INTO Bible VALUES (43, 3, 17, 'Sample passage')")
            library.import_file(bible)
            selected = {}
            for prefix in ("a", "b"):
                for kind, schema, rows in (
                    ("bok", "CREATE TABLE Book (Topic TEXT, Content TEXT)",
                     [("First topic", "First"), ("Second topic", (prefix + " book line<br>") * 200)]),
                    ("cmt", "CREATE TABLE Commentary (Book INTEGER, Chapter INTEGER, FromVerse INTEGER, ToVerse INTEGER, Scripture TEXT)",
                     [(43, 3, 17, 17, (prefix + " commentary line<br>") * 200)]),
                    ("dct", "CREATE TABLE Dictionary (Word TEXT, Definition TEXT)",
                     [("G25", (prefix + " dictionary line<br>") * 200)]),
                ):
                    sample = root / f"{prefix}.{kind}.mybible"
                    with sqlite3.connect(sample) as conn:
                        conn.execute(schema)
                        # Duplicate display names ensure selection is by file key.
                        conn.execute("CREATE TABLE Details (Description TEXT, Abbreviation TEXT)")
                        conn.execute("INSERT INTO Details VALUES (?, ?)", ("Same label", kind))
                        table = {"bok": "Book", "cmt": "Commentary", "dct": "Dictionary"}[kind]
                        placeholders = ",".join("?" for _ in rows[0])
                        conn.executemany(f"INSERT INTO {table} VALUES ({placeholders})", rows)
                    module = library.import_file(sample)[0]
                    if prefix == "b":
                        selected[kind] = module

            reader = WordStudyWxFrame(library)
            app.Yield()
            reader.main_tabs.SetSelection(1)
            reader.book_choice.SetSelection(reader.book_modules.index(selected["bok"]))
            reader.on_book_module(None)
            reader.topic_list.SetStringSelection("Second topic")
            reader.on_topic_selected(None)
            app.Yield()
            reader.article_view.Scroll(0, 20)
            reader.commentary_choice.SetSelection(reader.commentary_modules.index(selected["cmt"]))
            reader.refresh_commentary()
            reader.study.SetSelection(0)
            app.Yield()
            reader.commentary_view.SetFirstVisibleLine(25)
            reader.study.SetSelection(1)
            reader.dictionary_choice.SetSelection(reader.dictionary_modules.index(selected["dct"]))
            reader.dictionary_term.ChangeValue("G25")
            reader.lookup_dictionary()
            app.Yield()
            reader.dictionary_view.SetFirstVisibleLine(30)
            reader.dictionary_term.ChangeValue("unsubmitted text")
            expected = reader._capture_study_position()
            assert expected.book.scroll[1] > 0
            assert expected.commentary.scroll[1] > 0
            assert expected.dictionary.scroll[1] > 0
            assert expected.dictionary.item == "G25"
            reader.Close()
            app.Yield()

            reopened = WordStudyWxFrame(Library(library.data_dir))
            app.Yield()
            assert reopened.main_tabs.GetSelection() == 1
            assert reopened.study.GetSelection() == 1
            assert reopened.current_article == (selected["bok"], "Second topic")
            assert reopened.topic_list.GetStringSelection() == "Second topic"
            assert reopened.dictionary_term.GetValue() == "G25"
            assert "b dictionary line" in reopened.dictionary_view.GetText()
            assert "b commentary line" in reopened.commentary_view.GetText()
            assert reopened._capture_study_position() == expected
            reopened.study.SetSelection(0)
            app.Yield()
            assert reopened.commentary_view.GetFirstVisibleLine() == expected.commentary.scroll[1]
            # New sessions must also safely fall back if the old modules vanish.
            reopened.Close()
            app.Yield()
            for module in selected.values():
                library.uninstall_module(module)
            fallback = WordStudyWxFrame(Library(library.data_dir))
            app.Yield()
            assert fallback.current_article is None
            assert fallback.dictionary_term.GetValue() == "G25"
            assert "a dictionary line" in fallback.dictionary_view.GetText()
            assert "a commentary line" in fallback.commentary_view.GetText()
            assert fallback.commentary_view.GetFirstVisibleLine() == 0
            fallback.Close()
            app.Yield()

        # Opening the module manager from Preferences must not overwrite the
        # first-use choice with the checkbox's previous value on OK.
        original_preferences = frame.session.preferences
        frame.session.preferences = replace(
            original_preferences, online_module_downloads=False,
            module_online_choice_made=False,
        )

        def fake_manage(_event, *, parent):
            assert isinstance(parent, wx.Dialog)
            frame.save_module_online_choice(True)

        def fake_preferences_modal(dialog):
            button = wx.FindWindowByLabel("Add/Remove Modules", dialog)
            assert isinstance(button, wx.Button)
            event = wx.CommandEvent(wx.EVT_BUTTON.typeId, button.GetId())
            event.SetEventObject(button)
            button.GetEventHandler().ProcessEvent(event)
            checkbox = wx.FindWindowByLabel("Enable online module downloads", dialog)
            assert checkbox.GetValue()
            return wx.ID_OK

        with patch.object(frame, "on_manage", side_effect=fake_manage) as opened, \
                patch.object(wx.Dialog, "ShowModal", fake_preferences_modal):
            frame.on_preferences(None)
            opened.assert_called_once()
        assert frame.session.preferences.online_module_downloads
        assert frame.session.preferences.module_online_choice_made
        frame.session.preferences = original_preferences
        frame.session.preference_store.save(original_preferences)

        # Exercise actual inline-image decoding and memory-backed wxHTML.
        from base64 import b64decode
        from .markup import Span
        sample_png = b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAACAAAAASCAIAAAC1qksF"
            "AAAAH0lEQVR4nGMIaj1DU8QwasGoBaMWjFowasGoBfSwAACdZK7uIuotkwAAAABJRU5ErkJggg=="
        )
        frame.article_view.show_article(
            "Preview image", [Span("Before image."), Span("", image="preview.png"),
                              Span("After image.")],
            lambda name: sample_png if name == "preview.png" else None,
        )
        assert '<img src="memory:' in frame.article_view._article_html
        assert len(frame.article_view._files) == 1

        # An unsplit second pane must remain hidden; toggling it should
        # reveal it only while split, with no startup overlay.
        previous_parallel = frame.session.parallel_bible
        frame.session.parallel_bible = object()  # UI-only smoke sentinel
        frame.parallel_toggle.SetValue(True)
        frame.adjust_parallel()
        assert frame.reader_split.IsSplit()
        assert frame.parallel_view.IsShown()
        frame.parallel_toggle.SetValue(False)
        frame.adjust_parallel()
        assert not frame.reader_split.IsSplit()
        assert not frame.parallel_view.IsShown()
        frame.session.parallel_bible = previous_parallel
        frame.main_tabs.SetSelection(1)
        app.Yield()
        frame.main_tabs.SetSelection(0)
        app.Yield()
        frame.Destroy()
        return 0
    app.MainLoop()
    return 0
