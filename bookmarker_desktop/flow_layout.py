"""Simple wrapping flow layout for chips and buttons."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QSizePolicy


class FlowLayout(QLayout):
    def __init__(self, parent=None, margin: int = 0, h_spacing: int = 6, v_spacing: int = 6):
        super().__init__(parent)
        self._items: list = []
        self._h = h_spacing
        self._v = v_spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = effective.x()
        y = effective.y()
        line_height = 0
        for item in self._items:
            if item.widget() is not None and not item.widget().isVisible():
                continue
            hint = item.sizeHint()
            next_x = x + hint.width() + self._h
            if next_x - self._h > effective.right() and line_height > 0:
                x = effective.x()
                y = y + line_height + self._v
                next_x = x + hint.width() + self._h
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_height = max(line_height, hint.height())
        return y + line_height - rect.y() + m.bottom()


class CardGridLayout(QLayout):
    """Responsive bookmark grid that also supports a single-column list mode.

    In grid mode cards are stretched into equal-width columns (like CSS
    ``repeat(auto-fill, minmax(270px, 1fr))``) and each card's height follows
    its width (16:9 thumbnail on top). In list mode every card takes the full
    width and keeps the compact horizontal layout.
    """

    def __init__(self, parent=None, min_column_width: int = 270, max_column_width: int = 420,
                 h_spacing: int = 12, v_spacing: int = 12):
        super().__init__(parent)
        self._items: list = []
        self._min_col = int(min_column_width)
        self._max_col = int(max_column_width)
        self._h = int(h_spacing)
        self._v = int(v_spacing)
        self.list_mode = False
        self.setContentsMargins(2, 2, 6, 12)

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._min_col, self.heightForWidth(self._min_col))

    def minimumSize(self) -> QSize:  # noqa: N802
        return QSize(min(180, self._min_col), 0)

    def _place_row(self, row: list, row_height: int, x0: float, y: int,
                   cell_w: float, card_w: int, test_only: bool) -> int:
        for col, item in enumerate(row):
            cell_x = x0 + col * (cell_w + self._h)
            x = int(round(cell_x + (cell_w - card_w) / 2.0))
            if not test_only:
                item.setGeometry(QRect(x, y, card_w, row_height))
        return y + row_height + self._v

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        avail = max(1, eff.width())
        items = list(self._items)
        if not items:
            return m.top() + m.bottom()

        if self.list_mode:
            y = eff.y()
            for it in items:
                height = max(1, int(it.sizeHint().height()))
                if not test_only:
                    it.setGeometry(QRect(eff.x(), y, avail, height))
                y += height + self._v
            total = (y - self._v) - eff.y()
            return total + m.top() + m.bottom()

        cols = max(1, int((avail + self._h) // (self._min_col + self._h)))
        cell_w = (avail - (cols - 1) * self._h) / float(cols)
        card_w = int(max(120, min(cell_w, self._max_col)))
        y = eff.y()
        row: list = []
        row_height = 0
        for it in items:
            widget = it.widget()
            if widget is not None and hasattr(widget, "grid_height_for_width"):
                height = int(widget.grid_height_for_width(card_w))
            else:
                height = int(it.sizeHint().height())
            row.append(it)
            row_height = max(row_height, height)
            if len(row) == cols:
                y = self._place_row(row, row_height, eff.x(), y, cell_w, card_w, test_only)
                row = []
                row_height = 0
        if row:
            y = self._place_row(row, row_height, eff.x(), y, cell_w, card_w, test_only)
        total = (y - self._v) - eff.y()
        return max(0, total) + m.top() + m.bottom()
