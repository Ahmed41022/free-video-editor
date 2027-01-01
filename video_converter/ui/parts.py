"""Small parts the whole window is made of: a row of choices, a layout that wraps, the message that
comes and goes, a button with its picture above its name."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLayout, QLayoutItem, QSizePolicy, QStatusBar,
    QToolButton, QWidget,
)

from . import icons, theme


def rule() -> QFrame:
    """A thin line between two groups, one above the other."""
    line = QFrame()
    line.setObjectName("rule")
    return line


def segments(*buttons: QWidget) -> QFrame:
    """A few buttons side by side, of which one is chosen."""
    frame = QFrame()
    frame.setObjectName("segments")
    row = QHBoxLayout(frame)
    row.setContentsMargins(3, 3, 3, 3)
    row.setSpacing(2)
    for button in buttons:
        button.setObjectName("segment")
        row.addWidget(button)
    return frame


class Flow(QLayout):
    """Widgets in a row, which goes on below when it is full. Rows are centered, or start where
    the text does."""

    def __init__(self, parent: Optional[QWidget] = None, spacing: int = 8, centered: bool = False):
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._gap, self._centered = spacing, centered
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> Optional[QLayoutItem]:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> Optional[QLayoutItem]:
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, True)

    def sizeHint(self) -> QSize:
        sizes = [item.sizeHint() for item in self._items if not item.isEmpty()]
        m = self.contentsMargins()
        return QSize(
            sum(s.width()
                for s in sizes) + self._gap * max(len(sizes) - 1, 0) + m.left() + m.right(),
            max((s.height() for s in sizes), default=0) + m.top() + m.bottom())

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _arrange(self, rect: QRect, move: bool) -> int:
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        rows: list[list[tuple[QLayoutItem, QSize]]] = [[]]
        used = 0
        for item in self._items:
            if item.isEmpty():
                continue
            size = item.sizeHint()
            if rows[-1] and used + self._gap + size.width() > area.width():
                rows.append([])
                used = 0
            used += size.width() + (self._gap if rows[-1] else 0)
            rows[-1].append((item, size))
        parent = self.parentWidget()
        rtl = parent is not None and parent.layoutDirection() == Qt.LayoutDirection.RightToLeft
        y = area.y()
        for row in rows:
            if not row:
                continue
            width = sum(s.width() for _, s in row) + self._gap * (len(row) - 1)
            height = max(s.height() for _, s in row)
            x = max((area.width() - width) // 2, 0) if self._centered else 0
            for item, size in row:
                if move:
                    left = area.right() + 1 - x - size.width() if rtl else area.x() + x
                    item.setGeometry(QRect(QPoint(left, y + (height - size.height()) // 2), size))
                x += size.width() + self._gap
            y += height + self._gap
        return y - self._gap - rect.y() + m.bottom()


def tool_button(icon: str, text: str, tip: str = "") -> QToolButton:
    """A tool at the edge of the window: its picture with its name below."""
    button = QToolButton()
    button.setObjectName("tool")
    button.setProperty("iconName", icon)
    button.setText(text)
    button.setToolTip(tip or text)
    button.setCheckable(True)
    button.setIconSize(QSize(22, 22))
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
    button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return button


def icon_button(icon: str, tip: str, text: str = "", checkable: bool = False) -> QToolButton:
    button = QToolButton()
    button.setProperty("iconName", icon)
    button.setIcon(icons.icon(icon))
    button.setToolTip(tip)
    button.setAccessibleName(text or tip)
    button.setCheckable(checkable)
    button.setIconSize(QSize(18, 18))
    if text:
        button.setText(text)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    return button


class Messages(QStatusBar):
    """The window's messages. They come up over the picture and go away by themselves, so no strip
    of the window is kept for them. (A status bar is what the rest of the window talks to.)"""

    def __init__(self, over: QWidget, picture: QWidget):
        """Shown in the window `over`, at the foot of its `picture`, where nothing is covered."""
        super().__init__()
        self.hide()
        self.over, self.picture = over, picture
        self.toast = QLabel(over)
        self.toast.setObjectName("toast")
        self.toast.setWordWrap(True)
        self.toast.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.toast.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.toast.hide()
        self._away = QTimer(self, singleShot=True, timeout=self.toast.hide)
        self.messageChanged.connect(self._changed)
        over.installEventFilter(self)

    def setVisible(self, _visible: bool) -> None:
        super().setVisible(False)

    def _changed(self, text: str) -> None:
        if not text:
            self._away.start(150)
            return
        self._away.start(12000)  # also one that was meant to stay
        self.toast.setText(text)
        self.toast.setAccessibleName(text)
        self._place()
        self.toast.show()
        self.toast.raise_()

    def _place(self) -> None:
        widest = max(min(self.over.width() - 40, 560), 120)
        metrics = self.toast.fontMetrics()
        width = min(metrics.horizontalAdvance(self.toast.text()) + 44, widest)
        self.toast.setFixedWidth(width)
        height = self.toast.heightForWidth(width)
        self.toast.setFixedHeight(max(height, metrics.height() + 20))
        if self.picture.isVisible():
            foot = self.picture.mapTo(self.over, self.picture.rect().bottomLeft())
            x, y = foot.x() + (self.picture.width() - width) // 2, foot.y()
        else:
            x, y = (self.over.width() - width) // 2, self.over.height()
        x = min(max(x, 8), max(self.over.width() - width - 8, 8))
        self.toast.move(x, y - self.toast.height() - 14)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.over and event.type() == QEvent.Type.Resize and self.toast.isVisible():
            self._place()
        return False


def lead(label: QLabel) -> QLabel:
    """Line the label up with the side its language starts on, also when its words are in Latin
    letters (which Qt would put on the left)."""
    if QApplication.layoutDirection() == Qt.LayoutDirection.RightToLeft:
        label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute
            | Qt.AlignmentFlag.AlignVCenter)
    return label


def faint(text: str = "", wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setObjectName("muted")
    label.setWordWrap(wrap)
    return label


def repolish(widget: QWidget) -> None:
    """Show a change of the widget's name or of a property its style depends on."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def color(name: str) -> str:
    return theme.colors()[name]
