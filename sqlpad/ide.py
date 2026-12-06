"""A small native SQL IDE (PyQt5) on top of the SQLPad core.

Top pane: write SQL. Ctrl+Enter runs the selection, or the statement under the
cursor; Ctrl+Shift+Enter runs the whole editor. Results show in a grid below.
Left: a database browser (database -> tables -> columns). Every subfolder of
data/ is a database; double-click one to make it the active database (same as
`USE name;`). Toolbar: dialect switcher, open/save .sql, export results to CSV,
Sync (load new/changed CSVs). Same DuckDB files as the CLI.
"""

from __future__ import annotations

import csv
import datetime as dt
import decimal
import os
import re

from . import catalog, core, dialects, render
from .server import ServerError

try:
    from PyQt5.QtCore import QSettings, QSize, Qt, QTimer, QUrl, pyqtSignal
    from PyQt5.QtGui import (
        QColor, QDesktopServices, QFont, QFontMetrics, QFontMetricsF,
        QKeySequence, QPainter, QSyntaxHighlighter, QTextCharFormat, QTextCursor, QTextDocument,
    )
    from PyQt5.QtWidgets import (
        QAbstractItemView, QAction, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
        QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
        QPlainTextEdit, QPushButton, QSizePolicy, QTextEdit,
        QShortcut, QSplitter, QTableWidget, QTableWidgetItem, QToolBar,
        QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
    )
    _HAVE_QT = True
except Exception:  # noqa: BLE001
    _HAVE_QT = False


# --------------------------------------------------------------------------- #
#  Syntax highlighting
# --------------------------------------------------------------------------- #
_KEYWORDS = (
    "select from where group by having order limit offset join inner left right "
    "full outer cross on using union all intersect except with as distinct case "
    "when then else end and or not in is null like between exists asc desc "
    "insert into values update set delete create replace table view temp temporary "
    "drop alter add column primary key foreign references default cast try_cast "
    "qualify over partition range rows unbounded preceding following current row "
    "count sum avg min max coalesce nullif round date timestamp interval "
    "generate_series unnest describe show pragma explain"
).split()


# words written before "(" that are not function calls
_NOT_FUNCTIONS = frozenset(
    "in exists values as on using over and or not into from join where select table any all "
    "some partition by when then else case is like between with recursive union key "
    "primary references unique check foreign index view".split())


def _function_names(dialect) -> "frozenset | None":
    """Built-in function names to colour for a dialect; None colours any name(."""
    if dialect.key in ("mysql", "mysql_server"):
        from .mysql.functions import MYSQL_FUNCTIONS
        return MYSQL_FUNCTIONS
    return None


_DUCK_LINE = re.compile(r"^LINE (\d+):", re.MULTILINE)
_MYSQL_LINE = re.compile(r"\bat line (\d+)\b")


def _editor_lines(error: str, statement: str, translated: "str | None", stmt_line: int) -> str:
    """Engines count lines from the start of the statement; show the editor's line instead.

    `stmt_line` is the editor line (0-based) where `statement` starts. With a translation
    the engine saw other text: map only when it kept the statement's line breaks.
    """
    if translated is not None and translated.count("\n") != statement.count("\n"):
        return _DUCK_LINE.sub(r"LINE \1 (of the SQL as run):", error)

    def duck(m: "re.Match") -> str:
        return f"LINE {stmt_line + int(m.group(1))}:"

    out, pos = [], 0
    for m in _DUCK_LINE.finditer(error):        # keep the "^" under the same character
        new = duck(m)
        out.append(error[pos:m.start()] + new)
        pos = m.end()
        line_end = error.find("\n", pos)
        if line_end >= 0:
            caret_end = error.find("\n", line_end + 1)
            caret_end = len(error) if caret_end < 0 else caret_end
            caret = error[line_end + 1:caret_end]
            if caret.strip() == "^":
                grow = len(new) - len(m.group(0))
                out.append(error[pos:line_end + 1] + " " * grow + caret)
                pos = caret_end
    out.append(error[pos:])
    error = "".join(out)
    return _MYSQL_LINE.sub(lambda m: f"at line {stmt_line + int(m.group(1))}", error)


def _fmt(color: str, *, bold: bool = False, italic: bool = False) -> "QTextCharFormat":
    f = QTextCharFormat()
    f.setForeground(QColor(color))
    if bold:
        f.setFontWeight(QFont.Bold)
    if italic:
        f.setFontItalic(True)
    return f


class SqlHighlighter(QSyntaxHighlighter):
    """Keyword / number / string / comment colouring for a dark theme."""

    _CALL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\(")

    def __init__(self, document, functions=None):
        super().__init__(document)
        kw = _fmt("#4fc1ff", bold=True)
        self.keyword_rules = [(re.compile(rf"\b{k}\b", re.IGNORECASE), kw) for k in _KEYWORDS]
        self.functions = functions                  # names to colour as functions; None = any name(
        self._func_fmt = _fmt("#e5c07b")           # gold: distinct from text and keywords
        self.rules = []                             # applied after functions: they win
        self.rules.append((re.compile(r"\b\d+(\.\d+)?\b"), _fmt("#b5cea8")))
        self.rules.append((re.compile(r"'[^']*'"), _fmt("#ce9178")))
        self.rules.append((re.compile(r'"[^"]*"'), _fmt("#ce9178")))
        self.rules.append((re.compile(r"`[^`]*`"), _fmt("#ce9178")))
        self.rules.append((re.compile(r"--[^\n]*"), _fmt("#6a9955", italic=True)))
        self._block_fmt = _fmt("#6a9955", italic=True)

    def set_functions(self, functions) -> None:
        """A set of lower-case function names (a dialect's built-ins), or None for any name(."""
        if functions != self.functions:
            self.functions = functions
            self.rehighlight()

    def highlightBlock(self, text: str) -> None:  # noqa: N802 (Qt signature)
        for pattern, fmt in self.keyword_rules:
            for m in pattern.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), fmt)
        # a function is its name followed directly by "(" (MySQL wants no space there)
        for m in self._CALL.finditer(text):
            name = m.group(1).lower()
            if name in _NOT_FUNCTIONS:
                continue
            if self.functions is None or name in self.functions:
                self.setFormat(m.start(1), len(name), self._func_fmt)
        for pattern, fmt in self.rules:
            for m in pattern.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), fmt)

        # multi-line /* ... */ comments, overriding the above within their span
        self.setCurrentBlockState(0)
        start = 0 if self.previousBlockState() == 1 else text.find("/*")
        while start >= 0:
            end = text.find("*/", start)
            if end == -1:
                self.setCurrentBlockState(1)
                length = len(text) - start
            else:
                length = end - start + 2
            self.setFormat(start, length, self._block_fmt)
            start = text.find("/*", start + length)


# --------------------------------------------------------------------------- #
#  Editor / results widgets
# --------------------------------------------------------------------------- #
def _wheel_zoom(widget, event) -> bool:
    """Ctrl+wheel zooms (emits +1/-1) instead of scrolling. True if handled."""
    if not event.modifiers() & Qt.ControlModifier:
        return False
    delta = event.angleDelta().y()
    if delta:
        widget.zoom_requested.emit(1 if delta > 0 else -1)
    event.accept()
    return True


class _LineNumberArea(QWidget):
    """The gutter left of the editor that shows line numbers."""

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):  # noqa: N802 (Qt signature)
        return QSize(self.editor.gutter_width(), 0)

    def paintEvent(self, event):  # noqa: N802 (Qt signature)
        self.editor.paint_gutter(event)


class SqlEditor(QPlainTextEdit):
    """SQL editor with IDE-style Tab / Shift+Tab and Ctrl+wheel zoom.

    Tab with a selection indents every selected line (it never replaces the
    selection); Shift+Tab outdents. Without a selection, Tab inserts spaces up
    to the next 4-column stop.
    """

    INDENT = "    "
    zoom_requested = pyqtSignal(int)      # +1 zoom in, -1 zoom out

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.line_area = _LineNumberArea(self)
        self.blockCountChanged.connect(self._update_gutter_width)
        self.updateRequest.connect(self._update_gutter)
        self.cursorPositionChanged.connect(self.line_area.update)   # current line is brighter
        self._update_gutter_width()

    # ---- line numbers ------------------------------------------------------ #
    def gutter_width(self) -> int:
        digits = max(3, len(str(max(1, self.blockCount()))))
        return 14 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_gutter_width(self, *_args) -> None:
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)

    def _update_gutter(self, rect, dy) -> None:
        if dy:
            self.line_area.scroll(0, dy)
        else:
            self.line_area.update(0, rect.y(), self.line_area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_gutter_width()

    def setFont(self, font):  # noqa: N802 - the gutter follows the editor's zoom
        super().setFont(font)
        self.line_area.setFont(font)
        self._update_gutter_width()

    def resizeEvent(self, event):  # noqa: N802 (Qt signature)
        super().resizeEvent(event)
        cr = self.contentsRect()
        self.line_area.setGeometry(cr.left(), cr.top(), self.gutter_width(), cr.height())

    def paint_gutter(self, event) -> None:
        painter = QPainter(self.line_area)
        painter.fillRect(event.rect(), QColor("#1e1e1e"))
        current = self.textCursor().blockNumber()
        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        height = self.fontMetrics().height()
        width = self.line_area.width() - 8
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                painter.setPen(QColor("#c6c6c6") if number == current else QColor("#6e7681"))
                painter.drawText(0, top, width, height, Qt.AlignRight, str(number + 1))
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            number += 1
        painter.end()

    def wheelEvent(self, event):  # noqa: N802 (Qt signature)
        if not _wheel_zoom(self, event):
            super().wheelEvent(event)

    def keyPressEvent(self, event):  # noqa: N802 (Qt signature)
        key = event.key()
        if key in (Qt.Key_Tab, Qt.Key_Backtab) and not (
                event.modifiers() & (Qt.ControlModifier | Qt.AltModifier)):
            cursor = self.textCursor()
            if key == Qt.Key_Backtab or event.modifiers() & Qt.ShiftModifier:
                self._change_indent(cursor, indent=False)
            elif cursor.hasSelection():
                self._change_indent(cursor, indent=True)
            else:
                width = len(self.INDENT)
                cursor.insertText(" " * (width - cursor.positionInBlock() % width))
            event.accept()
            return
        super().keyPressEvent(event)

    def _change_indent(self, cursor: "QTextCursor", indent: bool) -> None:
        doc = self.document()
        had_selection = cursor.hasSelection()
        first = doc.findBlock(cursor.selectionStart())
        last = doc.findBlock(cursor.selectionEnd())
        # a selection that ends at the very start of a line does not include it
        if (had_selection and last.blockNumber() > first.blockNumber()
                and last.position() == cursor.selectionEnd()):
            last = last.previous()
        first_no, last_no = first.blockNumber(), last.blockNumber()

        cursor.beginEditBlock()
        for number in range(first_no, last_no + 1):
            block = doc.findBlockByNumber(number)
            edit = QTextCursor(block)
            text = block.text()
            if indent:
                if text.strip():              # leave blank lines alone
                    edit.insertText(self.INDENT)
            else:
                n = 1 if text.startswith("\t") else 0
                if not n:
                    while n < len(self.INDENT) and n < len(text) and text[n] == " ":
                        n += 1
                if n:
                    edit.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor, n)
                    edit.removeSelectedText()
        cursor.endEditBlock()

        if had_selection:                     # keep the edited lines selected
            start = doc.findBlockByNumber(first_no)
            end = doc.findBlockByNumber(last_no)
            cursor.setPosition(start.position())
            cursor.setPosition(end.position() + end.length() - 1, QTextCursor.KeepAnchor)
            self.setTextCursor(cursor)


def _sort_key(value):
    """NULL first (lowest, as in MySQL), then numbers, then dates/times, then text."""
    if value is None:
        return (0, 0)
    if isinstance(value, bool):
        return (1, int(value))
    if isinstance(value, (int, float, decimal.Decimal)):
        return (1, value)
    if isinstance(value, (dt.date, dt.time, dt.datetime, dt.timedelta)):
        return (2, str(value))
    return (3, str(value).casefold(), str(value))


class _SortItem(QTableWidgetItem):
    """A cell that sorts by its real value (9 < 10), not by its text ("10" < "9")."""

    def __init__(self, text: str, key):
        super().__init__(text)
        self._key = key

    def __lt__(self, other):  # noqa: D105
        try:
            return self._key < other._key
        except (AttributeError, TypeError):
            return self.text() < other.text()


def _cell_text(value, mysql_numbers: bool) -> str:
    """Text of one result cell; MySQL shows a whole DOUBLE as 2, not 2.0."""
    if value is None:
        return "NULL"
    if mysql_numbers and isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value)) if value or str(value)[0] != "-" else "-0"
    return str(value)


def _looks_numeric(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


class ResultsTable(QTableWidget):
    """Results grid: Ctrl+wheel zooms the grid; Ctrl+C / right-click copies cells.

    Click a cell, drag or Ctrl/Shift-click for several, or click a column header
    to select the whole column.
    """

    zoom_requested = pyqtSignal(int)
    insert_requested = pyqtSignal(str)    # text to put into the editor at the cursor

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._headers: list[str] = []
        self._sort: tuple[int, int] | None = None     # (column, Qt sort order) shown now
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setAlternatingRowColors(True)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(False)          # the ▲ / ▼ is in the header text
        # a header click sorts only; it must not select the column (Qt does by default)
        for signal in (header.sectionPressed, header.sectionEntered):
            try:
                signal.disconnect()
            except TypeError:
                pass
        header.sectionClicked.connect(self.toggle_sort)
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self._header_menu)

    # ---- content ------------------------------------------------------------ #
    def set_result(self, columns, rows, mysql_numbers: bool = False) -> None:
        self.clear()
        self._headers = [str(c) for c in columns]
        self._sort = None
        self.setColumnCount(len(columns))
        self.setRowCount(len(rows))
        self.setHorizontalHeaderLabels(self._headers)
        null_color = QColor("#777777")
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                item = _SortItem(_cell_text(val, mysql_numbers), _sort_key(val))
                if val is None:
                    item.setForeground(null_color)
                self.setItem(r, c, item)
        self.resizeColumnsToContents()

    def clear_result(self) -> None:
        self.clear()
        self._headers = []
        self._sort = None
        self.setRowCount(0)
        self.setColumnCount(0)

    # ---- sorting (header click: ▲ ascending, again: ▼ descending) ----------- #
    def toggle_sort(self, column: int) -> None:
        if self._sort and self._sort[0] == column and self._sort[1] == Qt.AscendingOrder:
            self.sort_by(column, Qt.DescendingOrder)
        else:
            self.sort_by(column, Qt.AscendingOrder)

    def sort_by(self, column: int, order) -> None:
        if not 0 <= column < len(self._headers):
            return
        self.sortItems(column, order)
        self._sort = (column, order)
        for c, name in enumerate(self._headers):
            mark = ""
            if c == column:
                mark = "  ▲" if order == Qt.AscendingOrder else "  ▼"
            self.horizontalHeaderItem(c).setText(name + mark)

    def _header_menu(self, pos) -> None:
        column = self.horizontalHeader().logicalIndexAt(pos)
        if column < 0:
            return
        menu = QMenu(self)
        menu.addAction("Sort ascending  ▲", lambda: self.sort_by(column, Qt.AscendingOrder))
        menu.addAction("Sort descending  ▼", lambda: self.sort_by(column, Qt.DescendingOrder))
        menu.addSeparator()
        menu.addAction("Select column", lambda: self.selectColumn(column))
        menu.exec_(self.horizontalHeader().mapToGlobal(pos))

    def wheelEvent(self, event):  # noqa: N802 (Qt signature)
        if not _wheel_zoom(self, event):
            super().wheelEvent(event)

    def keyPressEvent(self, event):  # noqa: N802 (Qt signature)
        if event.matches(QKeySequence.Copy):
            self.copy_cells()
        else:
            super().keyPressEvent(event)

    # ---- selection -> text ------------------------------------------------ #
    def _selected_grid(self) -> tuple[list[int], list[list[str]]]:
        """(columns, rows of cell texts) covering the selected cells, in grid order."""
        cells = {(i.row(), i.column()) for i in self.selectedIndexes()}
        if not cells:
            return [], []
        rows = sorted({r for r, _ in cells})
        cols = sorted({c for _, c in cells})
        grid = []
        for r in rows:
            line = []
            for c in cols:
                item = self.item(r, c)
                line.append(item.text() if (r, c) in cells and item is not None else "")
            grid.append(line)
        return cols, grid

    def _values(self) -> list[str]:
        cells = sorted((i.row(), i.column()) for i in self.selectedIndexes())
        return [self.item(r, c).text() for r, c in cells if self.item(r, c) is not None]

    def copy_cells(self, headers: bool = False) -> None:
        cols, grid = self._selected_grid()
        if not grid:
            return
        lines = ["\t".join(row) for row in grid]
        if headers:
            names = [self._headers[c] if c < len(self._headers) else "" for c in cols]
            lines.insert(0, "\t".join(names))
        QApplication.clipboard().setText("\n".join(lines))

    def values_as_list(self, quoted_in: bool = False) -> str:
        values = self._values()
        if quoted_in:                       # an IN (...) list: unique, strings quoted
            values = list(dict.fromkeys(values))
            plain = all(v == "NULL" or _looks_numeric(v) for v in values)
            if not plain:
                values = [v if v == "NULL" else "'" + v.replace("'", "''") + "'" for v in values]
            return "(" + ", ".join(values) + ")"
        return ", ".join(values)

    def _menu(self, pos) -> None:
        if not self.selectedIndexes():
            return
        menu = QMenu(self)
        menu.addAction("Copy\tCtrl+C", self.copy_cells)
        menu.addAction("Copy with column names", lambda: self.copy_cells(headers=True))
        menu.addSeparator()
        menu.addAction("Copy as list:  1, 2, 3",
                       lambda: QApplication.clipboard().setText(self.values_as_list()))
        menu.addAction("Copy as IN list:  (1, 2, 3)",
                       lambda: QApplication.clipboard().setText(self.values_as_list(True)))
        menu.addSeparator()
        menu.addAction("Insert into editor as list",
                       lambda: self.insert_requested.emit(self.values_as_list()))
        menu.addAction("Insert into editor as IN list",
                       lambda: self.insert_requested.emit(self.values_as_list(True)))
        menu.exec_(self.viewport().mapToGlobal(pos))


# --------------------------------------------------------------------------- #
#  One editor + its results: the window shows one, or two side by side (Split)
# --------------------------------------------------------------------------- #
class _FindField(QLineEdit):
    """Enter = next match, Shift+Enter = previous, Esc = close the find bar."""
    step = pyqtSignal(bool)        # True = backwards
    closed = pyqtSignal()

    def keyPressEvent(self, event):  # noqa: N802 (Qt signature)
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.step.emit(bool(event.modifiers() & Qt.ShiftModifier))
            return
        if event.key() == Qt.Key_Escape:
            self.closed.emit()
            return
        super().keyPressEvent(event)


class FindBar(QWidget):
    """Ctrl+F: find text in the editor. Every match is marked, the current one brighter."""
    _MAX_MARKS = 5000

    def __init__(self, editor: "SqlEditor", parent=None):
        super().__init__(parent)
        self.editor = editor
        self.setObjectName("findBar")
        self.field = _FindField()
        self.field.setPlaceholderText("Find  (Enter: next, Shift+Enter: previous, Esc: close)")
        self.field.setClearButtonEnabled(True)
        self.case = QCheckBox("Aa")
        self.case.setToolTip("Match case")
        self.count = QLabel("")
        self.count.setMinimumWidth(90)
        prev_b, next_b, close_b = QPushButton("↑"), QPushButton("↓"), QPushButton("✕")
        prev_b.setToolTip("Previous match (Shift+Enter, Shift+F3)")
        next_b.setToolTip("Next match (Enter, F3)")
        close_b.setToolTip("Close (Esc)")
        for b in (prev_b, next_b, close_b):
            b.setFixedWidth(28)
            b.setFocusPolicy(Qt.NoFocus)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 3, 6, 3)
        lay.setSpacing(4)
        lay.addWidget(self.field, 1)
        lay.addWidget(self.case)
        lay.addWidget(self.count)
        lay.addWidget(prev_b)
        lay.addWidget(next_b)
        lay.addWidget(close_b)

        self.field.textChanged.connect(lambda _t: self._search_from_here())
        self.field.step.connect(self.find)
        self.field.closed.connect(self.close_bar)
        self.case.toggled.connect(lambda _on: self._search_from_here())
        prev_b.clicked.connect(lambda: self.find(True))
        next_b.clicked.connect(lambda: self.find(False))
        close_b.clicked.connect(self.close_bar)
        editor.textChanged.connect(self._refresh)
        self.setVisible(False)

    # ---- public ----------------------------------------------------------- #
    def open_bar(self) -> None:
        """Show the bar; a one-line selection in the editor becomes the search text."""
        selected = self.editor.textCursor().selectedText()
        if selected and " " not in selected:          # Qt's paragraph separator
            self.field.blockSignals(True)
            self.field.setText(selected)
            self.field.blockSignals(False)
        self.setVisible(True)
        self.field.setFocus()
        self.field.selectAll()
        self._refresh()

    def close_bar(self) -> None:
        self.setVisible(False)
        self.editor.setExtraSelections([])
        self.editor.setFocus()

    def find(self, backward: bool = False) -> bool:
        """Move to the next (or previous) match, wrapping around. True if found."""
        text = self.field.text()
        if not text:
            self._refresh()
            return False
        doc = self.editor.document()
        flags = self._flags() | (QTextDocument.FindBackward if backward else QTextDocument.FindFlags())
        found = doc.find(text, self.editor.textCursor(), flags)
        if found.isNull():                                  # wrap around
            start = QTextCursor(doc)
            start.movePosition(QTextCursor.End if backward else QTextCursor.Start)
            found = doc.find(text, start, flags)
        if not found.isNull():
            self.editor.setTextCursor(found)
            self.editor.centerCursor()
        self._refresh()
        return not found.isNull()

    # ---- internals -------------------------------------------------------- #
    def _flags(self):
        return QTextDocument.FindCaseSensitively if self.case.isChecked() else QTextDocument.FindFlags()

    def _search_from_here(self) -> None:
        """While typing: keep the match where it starts, grow it, or find the next one."""
        cursor = self.editor.textCursor()
        cursor.setPosition(cursor.selectionStart())
        self.editor.setTextCursor(cursor)
        if not self.find(False):
            self.editor.setTextCursor(cursor)

    def _matches(self) -> list:
        text = self.field.text()
        if not text:
            return []
        doc, flags = self.editor.document(), self._flags()
        out, cursor = [], QTextCursor(doc)
        while len(out) < self._MAX_MARKS:
            cursor = doc.find(text, cursor, flags)
            if cursor.isNull():
                break
            out.append(cursor)
        return out

    def _refresh(self) -> None:
        if not self.isVisible():
            return
        matches = self._matches()
        current = self.editor.textCursor()
        marks, index = [], 0
        for i, m in enumerate(matches):
            is_current = (m.selectionStart() == current.selectionStart()
                          and m.selectionEnd() == current.selectionEnd())
            if is_current:
                index = i + 1
            sel = QTextEdit.ExtraSelection()
            sel.cursor = m
            sel.format.setBackground(QColor("#9e6a03" if is_current else "#623315"))
            marks.append(sel)
        self.editor.setExtraSelections(marks)
        if not self.field.text():
            self.count.setText("")
        elif not matches:
            self.count.setText("No results")
        else:
            more = "+" if len(matches) >= self._MAX_MARKS else ""
            self.count.setText(f"{index} of {len(matches)}{more}" if index else f"{len(matches)}{more} found")
        self.count.setStyleSheet("color:#f48771;" if self.field.text() and not matches else "")


class QueryPane(QWidget):
    def __init__(self, name: str, text: str, parent=None):
        super().__init__(parent)
        self.name = name
        self.current_file: str | None = None
        self.last_result: tuple[list[str], list] | None = None

        self.title = QLabel(name)
        self.title.setObjectName("paneTitle")
        self.title.setVisible(False)                 # shown only while split

        self.editor = SqlEditor()
        self.editor.setPlainText(text)
        self.highlighter = SqlHighlighter(self.editor.document())

        self.table = ResultsTable()
        self.status = QLabel("Ready")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        # long status / title text must never force the pane wider (keeps Split at 50/50)
        for label in (self.status, self.title):
            label.setSizePolicy(QSizePolicy.Ignored, label.sizePolicy().verticalPolicy())
            label.setMinimumWidth(1)

        results = QWidget()
        rlay = QVBoxLayout(results)
        rlay.setContentsMargins(0, 0, 0, 0)
        rlay.addWidget(self.table)
        rlay.addWidget(self.status)

        self.find_bar = FindBar(self.editor)
        top = QWidget()
        tlay = QVBoxLayout(top)
        tlay.setContentsMargins(0, 0, 0, 0)
        tlay.setSpacing(0)
        tlay.addWidget(self.find_bar)
        tlay.addWidget(self.editor)

        vsplit = QSplitter(Qt.Vertical)
        vsplit.addWidget(top)
        vsplit.addWidget(results)
        vsplit.setSizes([380, 340])

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.title)
        lay.addWidget(vsplit)

    def mark_active(self, active: bool, split: bool) -> None:
        self.title.setVisible(split)
        self.title.setText(f"  {self.name}" + ("   ● active (Ctrl+Enter runs here)" if active else ""))
        self.title.setProperty("active", active)
        self.title.setStyleSheet(
            "background:#094771; color:#ffffff; padding:3px;" if active
            else "background:#2d2d30; color:#9d9d9d; padding:3px;")


# --------------------------------------------------------------------------- #
#  Main window
# --------------------------------------------------------------------------- #
_FONT_MIN, _FONT_MAX, _FONT_DEFAULT = 7, 40, 12      # editor (A−/A+, Ctrl+Plus/Minus)
_GRID_MIN, _GRID_MAX, _GRID_DEFAULT = 6.0, 30.0, 9.0   # results grid + tree (Ctrl+wheel there)
_ROW_CAP = 10000                                       # rows drawn in the results grid

_STARTER = (
    "-- Ctrl+Enter runs the statement under the cursor (or selection).\n"
    "-- Ctrl+Shift+Enter runs everything.\n"
    "-- Editor text size: A-/A+, Ctrl+wheel here, Ctrl+Plus / Ctrl+Minus, Ctrl+0 resets.\n"
    "-- Double-click a database on the left to switch to it (or: USE <database>;)\n"
    "SHOW TABLES;\n"
)

# tree item roles
_ROLE = Qt.UserRole if _HAVE_QT else 0
_ACTIVE_COLOR = "#4fc1ff"
_MUTED_COLOR = "#8a8a8a"

_QSS = """
QMainWindow, QWidget { background:#1e1e1e; color:#d4d4d4; }
QPlainTextEdit { background:#1e1e1e; color:#d4d4d4; border:none;
                 selection-background-color:#264f78; }
QToolBar { background:#252526; border:0; spacing:6px; padding:4px; }
QToolBar QToolButton { color:#d4d4d4; padding:4px 8px; border-radius:4px; }
QToolBar QToolButton:hover { background:#37373d; }
QComboBox { background:#3c3c3c; color:#d4d4d4; padding:3px 6px; border-radius:4px; }
#findBar { background:#252526; border-bottom:1px solid #3c3c3c; }
#findBar QLineEdit { background:#3c3c3c; color:#d4d4d4; border:1px solid #3c3c3c;
                     padding:2px 4px; border-radius:3px; }
#findBar QLineEdit:focus { border:1px solid #007acc; }
#findBar QPushButton { background:#3c3c3c; color:#d4d4d4; border:0; padding:2px; border-radius:3px; }
#findBar QPushButton:hover { background:#505050; }
QTreeWidget { background:#252526; color:#d4d4d4; border:0; outline:0; }
QTreeWidget::item { padding:2px 0; }
QTreeWidget::item:hover { background:#2a2d2e; }
QTreeWidget::item:selected { background:#37373d; color:#ffffff; }
QMenu { background:#252526; color:#d4d4d4; border:1px solid #3c3c3c; }
QMenu::item { padding:5px 22px; }
QMenu::item:selected { background:#37373d; }
QMenu::separator { height:1px; background:#3c3c3c; margin:4px 0; }
QTableWidget { background:#1e1e1e; color:#d4d4d4; gridline-color:#333;
               alternate-background-color:#262626;
               selection-background-color:#264f78; selection-color:#ffffff; }
QTableWidget::item { color:#d4d4d4; }
QHeaderView::section { background:#2d2d30; color:#cccccc; padding:4px; border:0; }
QTableCornerButton::section { background:#2d2d30; border:0; }
QLabel#status { color:#9cdcfe; padding:4px 8px; }
QSplitter::handle { background:#333; }
QScrollBar:vertical { background:#1e1e1e; width:12px; margin:0; }
QScrollBar:horizontal { background:#1e1e1e; height:12px; margin:0; }
QScrollBar::handle:vertical { background:#424242; min-height:28px; border-radius:4px; margin:2px; }
QScrollBar::handle:horizontal { background:#424242; min-width:28px; border-radius:4px; margin:2px; }
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover { background:#5a5a5a; }
QScrollBar::add-line, QScrollBar::sub-line { width:0; height:0; }
QScrollBar::add-page, QScrollBar::sub-page { background:none; }
"""


class IdeWindow(QMainWindow):
    def __init__(self, db_path: str, dialect: dialects.Dialect):
        super().__init__()
        self.db_path = db_path
        self.dialect = dialect
        self.startup_problem = None
        try:
            self.con, report = core.connect_ex(db_path, dialect=dialect)
        except ServerError as exc:          # no MySQL here: fall back to the emulator
            self.startup_problem = str(exc)
            dialect = self.dialect = dialects.resolve("mysql")
            self.con, report = core.connect_ex(db_path, dialect=dialect)
        self.active_db = catalog.current_database(self.con)
        self.panes: list[QueryPane] = []
        self.pane: QueryPane | None = None       # the active one: Run, Open, Save act on it

        # zoom level is remembered between runs (git-ignored ini next to data/)
        self.settings = QSettings(
            str(catalog.data_dir().parent / "ide_settings.ini"), QSettings.IniFormat)
        try:
            size = int(self.settings.value("font_size", _FONT_DEFAULT))
        except (TypeError, ValueError):
            size = _FONT_DEFAULT
        self.font_size = max(_FONT_MIN, min(_FONT_MAX, size))
        # results grid + database tree have their own size (Ctrl+wheel over the grid);
        # the first time, keep the look they had when one zoom drove everything
        try:
            grid = float(self.settings.value("grid_font_size", round(self.font_size * 0.75, 1)))
        except (TypeError, ValueError):
            grid = _GRID_DEFAULT
        self.grid_size = max(_GRID_MIN, min(_GRID_MAX, grid))

        self.setWindowTitle("SQLPad IDE")
        self.resize(1100, 720)
        self._build_toolbar()
        self._build_body()
        self._apply_font()
        self._build_shortcuts()
        self.refresh_tree()
        self._update_db_label()
        if report is not None and (report.loaded or report.created or report.errors):
            self._show_sync_report(report)
        else:
            self.set_status("Ready")

    # ---- UI construction -------------------------------------------------- #
    def _build_toolbar(self) -> None:
        tb = QToolBar()
        tb.setMovable(False)
        self.addToolBar(tb)

        run = QAction("▶ Run", self); run.triggered.connect(self.run_current)
        run_all = QAction("⏩ Run all", self); run_all.triggered.connect(self.run_all)
        open_a = QAction("Open", self); open_a.triggered.connect(self.open_file)
        save_a = QAction("Save", self); save_a.triggered.connect(self.save_file)
        export = QAction("Export CSV", self); export.triggered.connect(self.export_csv)
        sync = QAction("⟳ Sync", self)
        sync.setToolTip("Load new or changed CSV files from the data/ folders")
        sync.triggered.connect(self.sync_databases)
        zoom_out = QAction("A−", self)
        zoom_out.setToolTip("Smaller editor text (Ctrl+Minus or Ctrl+wheel in the editor)")
        zoom_out.triggered.connect(lambda: self.zoom(-1))
        zoom_in = QAction("A+", self)
        zoom_in.setToolTip("Bigger editor text (Ctrl+Plus or Ctrl+wheel in the editor); Ctrl+0 resets. Results: Ctrl+wheel over them")
        zoom_in.triggered.connect(lambda: self.zoom(1))
        translated = QAction("⇄ SQL", self)
        translated.setToolTip("Show the DuckDB SQL this dialect runs for the selection / current statement")
        translated.triggered.connect(self.show_translation)
        self.split_action = QAction("⫽ Split", self)
        self.split_action.setToolTip(
            "Open side B next to A with a copy of the SQL, to run two versions and compare "
            "the results side by side (Ctrl+\\). Click into a side to make it the active one.")
        self.split_action.triggered.connect(self.toggle_split)
        find_a = QAction("⌕ Find", self)
        find_a.setToolTip("Find text in the editor (Ctrl+F; F3 / Shift+F3 next / previous)")
        find_a.triggered.connect(lambda: self.pane.find_bar.open_bar())
        for a in (run, run_all, open_a, save_a, export, sync, translated, find_a, zoom_out, zoom_in,
                  self.split_action):
            tb.addAction(a)
        tb.addSeparator()

        self.db_label = QLabel()
        tb.addWidget(self.db_label)
        tb.addSeparator()

        tb.addWidget(QLabel(" Dialect: "))
        self.dialect_combo = QComboBox()
        keys = ["standard", "mysql", "bigquery", "mysql_server"]
        for key in keys:
            self.dialect_combo.addItem(dialects.DIALECTS[key].title, key)
        self.dialect_combo.setCurrentIndex(keys.index(self.dialect.key))
        self.dialect_combo.currentIndexChanged.connect(self.on_dialect_changed)
        tb.addWidget(self.dialect_combo)

    def _build_body(self) -> None:
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.itemDoubleClicked.connect(self.on_tree_double)
        self.tree.customContextMenuRequested.connect(self.on_tree_menu)

        self.pane_split = QSplitter(Qt.Horizontal)       # pane A, and B while split
        self._add_pane("A", _STARTER)

        hsplit = QSplitter(Qt.Horizontal)
        hsplit.addWidget(self.tree)
        hsplit.addWidget(self.pane_split)
        hsplit.setSizes([240, 860])
        self.setCentralWidget(hsplit)
        QApplication.instance().focusChanged.connect(self._on_focus_changed)

    # ---- panes (Split: a second editor + results side by side) ------------- #
    # Run / Open / Save / Export / results act on the active pane (last clicked or typed in).
    editor = property(lambda self: self.pane.editor)
    table = property(lambda self: self.pane.table)
    status = property(lambda self: self.pane.status)

    @property
    def last_result(self):
        return self.pane.last_result

    @last_result.setter
    def last_result(self, value):
        self.pane.last_result = value

    @property
    def current_file(self):
        return self.pane.current_file

    @current_file.setter
    def current_file(self, value):
        self.pane.current_file = value

    def _add_pane(self, name: str, text: str) -> "QueryPane":
        pane = QueryPane(name, text)
        pane.highlighter.set_functions(_function_names(self.dialect))
        pane.editor.zoom_requested.connect(self.zoom)
        pane.table.zoom_requested.connect(self.zoom_grid)
        pane.table.insert_requested.connect(lambda t, p=pane: self._insert_into(p, t))
        self.panes.append(pane)
        self.pane_split.addWidget(pane)
        self._set_active(pane)
        return pane

    def toggle_split(self) -> None:
        """Open side B with a copy of A's SQL, or close it."""
        if len(self.panes) == 1:
            a = self.panes[0]
            b = self._add_pane("B", a.editor.toPlainText())
            if hasattr(self, "grid_size"):
                self._apply_font()
            # half / half, once B is laid out (sizes set before that are ignored)
            QTimer.singleShot(0, lambda: self.pane_split.setSizes([10000, 10000]))
            b.status.setText("Side B: a copy of A's SQL. Change it, run it, compare with A.")
            b.editor.setFocus()
            self.split_action.setText("✕ Close B")
            return
        b = self.panes[-1]
        answer = QMessageBox.question(
            self, "Close side B", "Close side B? Its SQL and results will be gone.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if answer != QMessageBox.Yes:
            return
        self.panes.remove(b)
        b.setParent(None)
        b.deleteLater()
        self._set_active(self.panes[0])
        self.panes[0].editor.setFocus()
        self.split_action.setText("⫽ Split")

    def _set_active(self, pane: "QueryPane") -> None:
        self.pane = pane
        split = len(self.panes) > 1
        for p in self.panes:
            p.mark_active(p is pane, split)

    def _on_focus_changed(self, _old, new) -> None:
        widget = new
        while widget is not None:
            if widget in self.panes:
                if widget is not self.pane:
                    self._set_active(widget)
                return
            widget = widget.parentWidget()

    def _insert_into(self, pane: "QueryPane", text: str) -> None:
        self._set_active(pane)
        self.insert_into_editor(text)

    def _build_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+Return"), self, self.run_current)
        QShortcut(QKeySequence("Ctrl+Enter"), self, self.run_current)
        QShortcut(QKeySequence("Ctrl+Shift+Return"), self, self.run_all)
        QShortcut(QKeySequence("Ctrl+Shift+Enter"), self, self.run_all)
        QShortcut(QKeySequence.Open, self, self.open_file)
        QShortcut(QKeySequence.Save, self, self.save_file)
        for seq in ("Ctrl++", "Ctrl+=", "Ctrl+Plus"):
            QShortcut(QKeySequence(seq), self, lambda: self.zoom(1))
        for seq in ("Ctrl+-", "Ctrl+Minus"):
            QShortcut(QKeySequence(seq), self, lambda: self.zoom(-1))
        QShortcut(QKeySequence("Ctrl+0"), self, self.zoom_reset)
        QShortcut(QKeySequence("Ctrl+\\"), self, self.toggle_split)
        QShortcut(QKeySequence.Find, self, lambda: self.pane.find_bar.open_bar())
        QShortcut(QKeySequence("F3"), self, lambda: self._find_step(False))
        QShortcut(QKeySequence("Shift+F3"), self, lambda: self._find_step(True))

    def _find_step(self, backward: bool) -> None:
        bar = self.pane.find_bar
        if not bar.isVisible() or not bar.field.text():
            bar.open_bar()
        else:
            bar.find(backward)

    # ---- Zoom ------------------------------------------------------------- #
    def zoom(self, delta: int) -> None:
        self._set_font_size(self.font_size + delta)

    def zoom_reset(self) -> None:
        self._set_font_size(_FONT_DEFAULT)

    def zoom_grid(self, delta: int) -> None:
        """Ctrl+wheel over the results: grid and database tree only, not the editor."""
        size = max(_GRID_MIN, min(_GRID_MAX, self.grid_size + delta))
        if size != self.grid_size:
            self.grid_size = size
            self._apply_grid_font()
            self.settings.setValue("grid_font_size", size)

    def insert_into_editor(self, text: str) -> None:
        self.editor.insertPlainText(text)
        self.editor.setFocus()

    def _set_font_size(self, size: int) -> None:
        size = max(_FONT_MIN, min(_FONT_MAX, size))
        if size == self.font_size:
            return
        self.font_size = size
        self._apply_editor_font()
        self.settings.setValue("font_size", size)

    def _apply_font(self) -> None:
        self._apply_editor_font()
        self._apply_grid_font()

    def _apply_editor_font(self) -> None:
        """The editor only: results and the database tree keep their size."""
        editor_font = QFont("Consolas", self.font_size)
        for pane in self.panes:
            pane.editor.setFont(editor_font)
            pane.editor.setTabStopDistance(
                len(SqlEditor.INDENT) * QFontMetricsF(editor_font).horizontalAdvance(" "))

    def _apply_grid_font(self) -> None:
        side_font = QFont(self.tree.font())
        side_font.setPointSizeF(self.grid_size)
        self.tree.setFont(side_font)
        for pane in self.panes:
            t = pane.table
            t.setFont(side_font)
            t.horizontalHeader().setFont(side_font)
            t.verticalHeader().setFont(side_font)
            t.verticalHeader().setDefaultSectionSize(QFontMetrics(side_font).height() + 10)
            t.resizeColumnsToContents()

    # ---- Actions ---------------------------------------------------------- #
    def _current_sql(self) -> str:
        """The selection, or the statement under the cursor."""
        return self._current_sql_and_line()[0]

    def _current_sql_and_line(self) -> tuple[str, int]:
        """(the selection or the statement under the cursor, its first editor line, 0-based)."""
        cursor = self.editor.textCursor()
        selected = cursor.selectedText()
        if selected.strip():
            # QPlainTextEdit uses U+2029 as the newline in selected text
            line = self.editor.document().findBlock(cursor.selectionStart()).blockNumber()
            return selected.replace("\u2029", "\n"), line
        text = self.editor.toPlainText()
        span = render.statement_span_at(text, cursor.position(), self.dialect.key)
        if span is None:
            return "", 0
        return span[0], text.count("\n", 0, span[1])

    def run_current(self) -> None:
        self._execute(*self._current_sql_and_line())

    def run_all(self) -> None:
        self._execute(self.editor.toPlainText(), 0)

    def show_translation(self) -> None:
        """Show the DuckDB SQL that the current dialect would run (no execution)."""
        sql = self._current_sql() or self.editor.toPlainText()
        if self.dialect.translate is None:
            body = f"{self.dialect.title} runs as written: no translation."
        else:
            parts = []
            for stmt in render.split_statements(sql, self.dialect.key):
                try:
                    out = self.dialect.translate(stmt)
                except Exception as exc:  # noqa: BLE001
                    out = f"-- translator error: {exc}"
                parts.append(out.strip().rstrip(";") + ";")
            body = "\n\n".join(parts) if parts else "(nothing selected)"
        box = QDialog(self)
        box.setWindowTitle(f"{self.dialect.title}: SQL as run by DuckDB")
        box.resize(820, 420)
        lay = QVBoxLayout(box)
        view = QPlainTextEdit(body)
        view.setReadOnly(True)
        view.setFont(QFont("Consolas", 11))
        SqlHighlighter(view.document())
        lay.addWidget(view)
        box.exec_()

    def _execute(self, sql: str, first_line: int = 0) -> None:
        """Run the statements in `sql`; `first_line` is the editor line (0-based) of sql[0]."""
        statements = [(text, start) for text, start, _end in render.iter_statements(sql, self.dialect.key)]
        if not statements:
            self.set_status("nothing to run")
            return
        last = None
        total_ms = 0.0
        for stmt, start in statements:
            res = core.run_statement(self.con, stmt, self.dialect)
            total_ms += res.elapsed_ms
            if not res.ok:
                self._clear_table()
                self.last_result = None
                stmt_line = first_line + sql.count("\n", 0, start)
                message = f"✗ {_editor_lines(res.error, stmt, res.translated, stmt_line)}"
                if res.translated:      # errors refer to the DuckDB SQL: show it
                    message += f"\nran as (DuckDB): {' '.join(res.translated.split())[:300]}"
                self.set_status(message, error=True)
                self._after_execute()   # earlier statements may have changed things
                return
            if res.has_rows:
                last = res
        notes = "".join(f"\n{n}" for n in res.notes)   # real MySQL: rows affected, warnings
        if last is not None:
            self._show_result(last.columns, last.rows)
            self.last_result = (last.columns, last.rows)
            capped = (f" (showing the first {_ROW_CAP}; a header-click sort orders only those)"
                      if len(last.rows) > _ROW_CAP else "")
            self.set_status(f"{len(last.rows)} rows{capped} · {total_ms:.1f} ms{notes}")
        else:
            self._clear_table()
            self.last_result = None
            self.set_status(f"OK · {total_ms:.1f} ms{notes}")
        self._after_execute()

    def _show_result(self, columns, rows, cap: int = None) -> None:
        cap = cap or _ROW_CAP
        self.table.set_result(columns, rows[:cap],
                              mysql_numbers=self.dialect.key in ("mysql", "mysql_server"))

    def _clear_table(self) -> None:
        self.table.clear_result()

    # ---- Databases tree --------------------------------------------------- #
    def _after_execute(self) -> None:
        """A statement may have run USE / DDL: pick up the active db, redraw tree."""
        self._pick_up_active_db()
        self.refresh_tree()

    def _pick_up_active_db(self) -> None:
        try:
            cur = catalog.current_database(self.con)
        except Exception:  # noqa: BLE001
            return
        if cur != self.active_db:
            self.active_db = cur
            catalog.remember_active(cur, self.con)
            self._update_db_label()

    def _update_db_label(self) -> None:
        self.db_label.setText(
            f" Database: <b style='color:{_ACTIVE_COLOR}'>{self.active_db}</b> ")

    def refresh_tree(self) -> None:
        """Rebuild database -> table -> column tree, keeping what was expanded."""
        expanded: set[tuple] = set()
        first_build = self.tree.topLevelItemCount() == 0
        for i in range(self.tree.topLevelItemCount()):
            db_item = self.tree.topLevelItem(i)
            if db_item.isExpanded():
                expanded.add((db_item.data(0, _ROLE)[1],))
            for j in range(db_item.childCount()):
                t_item = db_item.child(j)
                if t_item.isExpanded():
                    expanded.add(t_item.data(0, _ROLE)[1:4])

        try:
            infos = catalog.list_databases(self.con)
            described = catalog.describe_all(self.con)
        except Exception as exc:  # noqa: BLE001
            self.set_status(f"cannot read databases: {exc}", error=True)
            return

        self.tree.clear()
        bold = QFont(self.tree.font())
        bold.setBold(True)
        for info in infos:
            tables = described.get(info.name, [])
            is_active = info.name == self.active_db
            db_item = QTreeWidgetItem([f"{info.name}  ({len(tables)})"])
            db_item.setData(0, _ROLE, ("db", info.name))
            if is_active:
                db_item.setFont(0, bold)
                db_item.setForeground(0, QColor(_ACTIVE_COLOR))
            source = f"data/{info.folder.name}/" if info.folder else "default database (tables you create)"
            db_item.setToolTip(0, f"{source}\nDouble-click to use · right-click for more")
            self.tree.addTopLevelItem(db_item)

            for schema, table, columns in tables:
                label = table if schema == "main" else f"{schema}.{table}"
                t_item = QTreeWidgetItem([label])
                t_item.setData(0, _ROLE, ("table", info.name, schema, table))
                db_item.addChild(t_item)
                for col, dtype in columns:
                    c_item = QTreeWidgetItem([f"{col}   {dtype}"])
                    c_item.setData(0, _ROLE, ("column", info.name, schema, table, col))
                    c_item.setForeground(0, QColor(_MUTED_COLOR))
                    t_item.addChild(c_item)

            if (info.name,) in expanded or (first_build and is_active):
                db_item.setExpanded(True)
            for j in range(db_item.childCount()):
                t_item = db_item.child(j)
                if t_item.data(0, _ROLE)[1:4] in expanded:
                    t_item.setExpanded(True)

    def _qualified(self, db: str, schema: str, table: str) -> str:
        if core.is_server(self.con):
            from .server import mq
            return f"{mq(db)}.{mq(table)}"
        return f"{catalog.qi(db)}.{catalog.qi(schema)}.{catalog.qi(table)}"

    def on_tree_double(self, item, _column: int = 0) -> None:
        data = item.data(0, _ROLE)
        if not data:
            return
        if data[0] == "db":
            self.switch_database(data[1])
        elif data[0] == "table":
            _kind, db, schema, table = data
            self._execute(f"SELECT * FROM {self._qualified(db, schema, table)} LIMIT 100")
        elif data[0] == "column":
            self.editor.insertPlainText(data[4])
            self.editor.setFocus()

    def on_tree_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        data = item.data(0, _ROLE) if item else None
        if not data:
            return
        menu = QMenu(self)
        if data[0] == "db":
            name = data[1]
            menu.addAction("Use this database", lambda: self.switch_database(name))
            info = next((i for i in catalog.list_databases(self.con) if i.name == name), None)
            if info is not None and info.folder is not None:
                menu.addSeparator()
                menu.addAction("Open data folder",
                               lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(info.folder))))
                menu.addAction("Reset from CSV files…", lambda: self.reset_database(name))
        elif data[0] == "table":
            _kind, db, schema, table = data
            q = self._qualified(db, schema, table)
            menu.addAction("Preview (100 rows)", lambda: self._execute(f"SELECT * FROM {q} LIMIT 100"))
            menu.addAction("Count rows", lambda: self._execute(f"SELECT COUNT(*) AS n FROM {q}"))
            menu.addAction("Insert name into editor",
                           lambda: (self.editor.insertPlainText(table), self.editor.setFocus()))
        else:
            return
        menu.exec_(self.tree.viewport().mapToGlobal(pos))

    def switch_database(self, name: str) -> None:
        try:
            catalog.use(self.con, name)
        except Exception as exc:  # noqa: BLE001
            self.set_status(f"✗ {str(exc).splitlines()[0]}", error=True)
            return
        self.active_db = name
        self._update_db_label()
        self.refresh_tree()
        self.set_status(f"active database: {name}")

    def _show_sync_report(self, report) -> None:
        text = report.summary()
        if report.errors:
            text += " — " + report.errors[0]
        self.set_status(text, error=bool(report.errors))

    def sync_databases(self) -> None:
        try:
            report = catalog.sync(self.con)
        except Exception as exc:  # noqa: BLE001
            self.set_status(f"✗ sync failed: {exc}", error=True)
            return
        self._after_execute()
        self._show_sync_report(report)

    def reset_database(self, name: str) -> None:
        answer = QMessageBox.warning(
            self, "Reset database",
            f"Reset '{name}' from its CSV files?\n\n"
            "This discards ALL changes you made in this database (updates, deletes, "
            "dropped or created tables) and reloads it exactly as the CSVs are.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        try:
            report = catalog.reset(self.con, name)
        except Exception as exc:  # noqa: BLE001
            self.set_status(f"✗ {str(exc).splitlines()[0]}", error=True)
            return
        self._after_execute()
        self._show_sync_report(report)

    def on_dialect_changed(self, index: int) -> None:
        key = self.dialect_combo.itemData(index)
        new = dialects.resolve(key)
        try:
            new_con = core.connect(self.db_path, dialect=new)
        except ServerError as exc:
            QMessageBox.warning(self, "MySQL (real server)", str(exc))
            self.dialect_combo.blockSignals(True)
            self.dialect_combo.setCurrentIndex(self.dialect_combo.findData(self.dialect.key))
            self.dialect_combo.blockSignals(False)
            return
        try:
            self.con.close()
        except Exception:  # noqa: BLE001
            pass
        self.con = new_con
        self.dialect = new
        for pane in self.panes:
            pane.highlighter.set_functions(_function_names(new))
        self.active_db = catalog.current_database(self.con)
        self._update_db_label()
        self.refresh_tree()
        self.set_status(f"dialect: {new.title}")

    def open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open SQL", os.path.dirname(os.path.abspath(self.db_path)),
            "SQL files (*.sql);;All files (*.*)")
        if not path:
            return
        with open(path, "r", encoding="utf-8") as fh:
            self.editor.setPlainText(fh.read())
        self.current_file = path
        self.setWindowTitle(f"SQLPad IDE — {os.path.basename(path)}")
        self.set_status(f"opened {path}")

    def save_file(self) -> None:
        path = self.current_file
        if not path:
            path, _ = QFileDialog.getSaveFileName(
                self, "Save SQL",
                os.path.dirname(os.path.abspath(self.db_path)),
                "SQL files (*.sql);;All files (*.*)")
            if not path:
                return
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(self.editor.toPlainText())
        self.current_file = path
        self.setWindowTitle(f"SQLPad IDE — {os.path.basename(path)}")
        self.set_status(f"saved {path}")

    def export_csv(self) -> None:
        if not self.last_result:
            self.set_status("no result to export — run a query first", error=True)
            return
        columns, rows = self.last_result
        path, _ = QFileDialog.getSaveFileName(
            self, "Export results to CSV",
            os.path.dirname(os.path.abspath(self.db_path)),
            "CSV files (*.csv);;All files (*.*)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(columns)
            w.writerows(rows)
        self.set_status(f"exported {len(rows)} rows → {path}")

    def set_status(self, text: str, error: bool = False) -> None:
        self.status.setText(text)
        # errors in a fixed-width font, so DuckDB's "^" lands under the right character
        self.status.setStyleSheet("color:#f48771; font-family:Consolas;" if error else "color:#9cdcfe;")

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt signature)
        try:
            self.con.close()
        except Exception:  # noqa: BLE001
            pass
        super().closeEvent(event)


def run_ide(db_path: str = core.DEFAULT_DB,
            dialect: dialects.Dialect | None = None) -> int:
    if not _HAVE_QT:
        print("PyQt5 is not available — cannot start the IDE.")
        return 1
    dial = dialect or dialects.DIALECTS[dialects.DEFAULT_DIALECT]
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(_QSS)
    win = IdeWindow(db_path, dial)
    win.show()
    if win.startup_problem:
        QMessageBox.warning(win, "MySQL (real server)",
                            win.startup_problem + "\n\nStarted with the MySQL emulator instead.")
    app.exec_()
    return 0
