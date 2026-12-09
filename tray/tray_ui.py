"""Ticket Progress tray app: the main window (theme, ticket cards, stage timeline, question card)."""

from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QPlainTextEdit, QProgressBar, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

import tray_core as core

# ----------------------------------------------------------------------------
# Theme
# ----------------------------------------------------------------------------

LIGHT = {
    "bg": "#f5f6f8", "side": "#eef0f4", "card": "#ffffff", "line": "#e2e5eb", "text": "#1b1f27",
    "muted": "#687082", "faint": "#9aa1ae", "accent": "#3b6fe0", "accent_hover": "#2d5fcf",
    "accent_soft": "#e9f0ff", "on_accent": "#ffffff", "amber": "#b45309", "amber_bg": "#fff8eb",
    "amber_line": "#f3cf8a", "green": "#15803d", "green_soft": "#dcfce7", "red": "#c2410c",
    "red_soft": "#fde8e1", "chip": "#eef0f4", "code": "#f6f7f9",
}
DARK = {
    "bg": "#15171c", "side": "#1a1d23", "card": "#21252c", "line": "#30353f", "text": "#e8eaef",
    "muted": "#9aa3b2", "faint": "#6b7280", "accent": "#6e9bff", "accent_hover": "#86acff",
    "accent_soft": "#22304d", "on_accent": "#0d1220", "amber": "#f2b15c", "amber_bg": "#2d2617",
    "amber_line": "#6a5222", "green": "#4ade80", "green_soft": "#173524", "red": "#fb8a6b",
    "red_soft": "#3a221c", "chip": "#2a2f38", "code": "#1b1e24",
}
C = dict(LIGHT)


def dark_mode() -> bool:
    try:
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except AttributeError:
        return QApplication.palette().color(QPalette.Window).lightness() < 128


def apply_theme(app: QApplication) -> None:
    C.clear()
    C.update(DARK if dark_mode() else LIGHT)
    app.setStyle("Fusion")
    pal = QPalette()
    for role, key in ((QPalette.Window, "bg"), (QPalette.Base, "card"), (QPalette.AlternateBase, "side"),
                      (QPalette.Text, "text"), (QPalette.WindowText, "text"), (QPalette.Button, "card"),
                      (QPalette.ButtonText, "text"), (QPalette.Highlight, "accent"),
                      (QPalette.HighlightedText, "on_accent"), (QPalette.PlaceholderText, "faint"),
                      (QPalette.ToolTipBase, "card"), (QPalette.ToolTipText, "text"), (QPalette.Link, "accent")):
        pal.setColor(role, QColor(C[key]))
    app.setPalette(pal)
    font = QFont("Segoe UI" if core.IS_WINDOWS else app.font().family())
    font.setPointSizeF(10)
    app.setFont(font)
    app.setStyleSheet(STYLE.format(**C))


STYLE = """
QMainWindow, QDialog {{ background: {bg}; }}
QWidget#page {{ background: {bg}; }}
QWidget#sidebar {{ background: {side}; border-right: 1px solid {line}; }}
QLabel {{ color: {text}; background: transparent; }}
QLabel#appTitle {{ font-size: 15pt; font-weight: 700; }}
QLabel#hostTitle {{ color: {muted}; font-size: 8.5pt; font-weight: 700; letter-spacing: 1px; }}
QLabel#hostStatus {{ color: {amber}; font-size: 8.5pt; }}
QLabel#muted {{ color: {muted}; }}
QLabel#small {{ color: {muted}; font-size: 8.5pt; }}
QLabel#h1 {{ font-size: 18pt; font-weight: 700; }}
QLabel#h1sub {{ color: {muted}; font-size: 12pt; }}
QLabel#section {{ color: {muted}; font-size: 8.5pt; font-weight: 700; letter-spacing: 1px; }}
QLabel#chip {{ background: {chip}; color: {muted}; border-radius: 10px; padding: 3px 10px; font-size: 8.5pt; }}
QLabel#pillAmber {{ background: {amber}; color: {card}; border-radius: 9px; padding: 2px 9px;
    font-size: 8pt; font-weight: 700; }}
QLabel#pillAccent {{ background: {accent_soft}; color: {accent}; border-radius: 9px; padding: 2px 9px;
    font-size: 8pt; font-weight: 700; }}
QLabel#question {{ font-size: 12.5pt; }}
QLabel#ok {{ color: {green}; }}
QLabel#err {{ color: {red}; }}
QLabel#empty {{ color: {faint}; font-size: 12pt; }}
QFrame#card {{ background: {card}; border: 1px solid {line}; border-radius: 12px; }}
QFrame#attention {{ background: {amber_bg}; border: 1px solid {amber_line}; border-radius: 12px; }}
QFrame#ticket {{ background: {card}; border: 1px solid {line}; border-radius: 10px; }}
QFrame#ticket:hover {{ border-color: {faint}; }}
QFrame#ticket[waiting="true"] {{ background: {amber_bg}; border-color: {amber_line}; }}
QFrame#ticket[selected="true"] {{ border: 2px solid {accent}; }}
QFrame#blocked {{ background: {red_soft}; border-radius: 10px; }}
QPushButton {{ background: {card}; color: {text}; border: 1px solid {line}; border-radius: 8px;
    padding: 7px 16px; }}
QPushButton:hover {{ border-color: {accent}; }}
QPushButton:disabled {{ color: {faint}; }}
QPushButton#primary {{ background: {accent}; color: {on_accent}; border: none; font-weight: 600; padding: 8px 20px; }}
QPushButton#primary:hover {{ background: {accent_hover}; }}
QPushButton#primary:disabled {{ background: {line}; color: {faint}; }}
QFrame#option {{ background: {card}; border: 1px solid {line}; border-radius: 10px; }}
QFrame#option:hover, QFrame#option:focus {{ border-color: {accent}; }}
QFrame#option[checked="true"] {{ border: 2px solid {accent}; background: {accent_soft}; }}
QPushButton#link {{ background: transparent; border: none; color: {accent}; padding: 2px 6px; }}
QPushButton#link:hover {{ text-decoration: underline; }}
QPushButton#flat {{ background: transparent; border: 1px solid transparent; color: {muted}; padding: 4px 10px; }}
QPushButton#flat:hover {{ border-color: {line}; color: {text}; }}
QPlainTextEdit {{ background: {card}; color: {text}; border: 1px solid {line}; border-radius: 8px;
    padding: 6px 8px; selection-background-color: {accent}; }}
QPlainTextEdit:focus {{ border: 1px solid {accent}; }}
QPlainTextEdit#code {{ background: {code}; font-family: "Cascadia Mono", Consolas, "DejaVu Sans Mono", monospace;
    font-size: 8.5pt; }}
QProgressBar {{ background: {chip}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}
QProgressBar[done="true"]::chunk {{ background: {green}; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {line}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {faint}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QToolTip {{ background: {card}; color: {text}; border: 1px solid {line}; padding: 4px; }}
QMenuBar {{ background: {side}; color: {text}; }}
QMenuBar::item:selected {{ background: {chip}; }}
QMenu {{ background: {card}; color: {text}; border: 1px solid {line}; }}
QMenu::item:selected {{ background: {accent_soft}; color: {text}; }}
QLineEdit, QSpinBox, QComboBox {{ background: {card}; color: {text}; border: 1px solid {line}; border-radius: 6px;
    padding: 5px 8px; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {accent}; }}
QListWidget {{ background: {card}; color: {text}; border: 1px solid {line}; border-radius: 8px; padding: 4px; }}
QListWidget::item {{ padding: 6px; border-radius: 6px; }}
QListWidget::item:selected {{ background: {accent_soft}; color: {text}; }}
"""


def label(text: str = "", name: str = "", wrap: bool = False, rich: bool = False) -> QLabel:
    lbl = QLabel(text)
    if name:
        lbl.setObjectName(name)
    lbl.setWordWrap(wrap)
    lbl.setTextFormat(Qt.RichText if rich else Qt.PlainText)
    return lbl


def card(name: str = "card") -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName(name)
    lay = QVBoxLayout(f)
    lay.setContentsMargins(18, 16, 18, 16)
    lay.setSpacing(10)
    return f, lay


def repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


def esc(text) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def open_question(t: dict) -> dict | None:
    for q in reversed(t.get("questions") or []):
        if not q.get("answer"):
            return q
    return None


# ----------------------------------------------------------------------------
# Widgets
# ----------------------------------------------------------------------------

class StatusDot(QWidget):
    def __init__(self, color: str, size: int = 8):
        super().__init__()
        self.color, self.d = color, size
        self.setFixedSize(size + 2, size + 2)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.color))
        p.drawEllipse(1, 1, self.d, self.d)


class TicketCard(QFrame):
    clicked = Signal()

    def __init__(self, t: dict, selected: bool):
        super().__init__()
        self.setObjectName("ticket")
        self.setCursor(Qt.PointingHandCursor)
        q = t.get("question")
        self.setProperty("waiting", bool(q))
        self.setProperty("selected", selected)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(6)
        ident = label(t["id"])
        ident.setStyleSheet("font-weight: 700;")
        top.addWidget(ident)
        top.addStretch(1)
        if q:
            top.addWidget(label("GATE" if q.get("gate") else "QUESTION", "pillAmber"))
        elif t.get("finished"):
            top.addWidget(label("DONE", "pillAccent"))
        lay.addLayout(top)
        title = t.get("title") or t.get("profile") or ""
        if title:
            tl = label("", "muted")
            tl.setText(QFontMetrics(tl.font()).elidedText(title, Qt.ElideRight, 230))
            tl.setToolTip(title)
            lay.addWidget(tl)
        stage = (f"Stage {t['current_step']} of {t['steps']} · {t['stage']}" if t.get("current_step")
                 else f"{t['steps']} stages")
        lay.addWidget(label(stage, "small"))
        bar = QProgressBar()
        bar.setTextVisible(False)
        bar.setRange(0, max(1, t.get("steps") or 1))
        bar.setValue(t.get("done") or 0)
        bar.setProperty("done", bool(t.get("finished")))
        lay.addWidget(bar)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()


class OptionButton(QFrame):
    """A choice of a question: a card with a bold title and a muted description. Click, Space or
    Enter chooses it. (A QFrame: its layout gives its size, also with wrapped text.)"""
    toggled = Signal(bool)

    def __init__(self, title: str, description: str, recommended: bool):
        super().__init__()
        self.setObjectName("option")
        self._checked = False
        self.setProperty("checked", False)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(8)
        t = label(title)
        t.setStyleSheet("font-weight: 600;")
        top.addWidget(t)
        if recommended:
            top.addWidget(label("recommended", "pillAccent"))
        top.addStretch(1)
        lay.addLayout(top)
        if description:
            lay.addWidget(label(description, "muted", wrap=True))
        for w in self.findChildren(QLabel):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, on: bool) -> None:
        if on == self._checked:
            return
        self._checked = on
        self.setProperty("checked", on)
        repolish(self)
        self.toggled.emit(on)

    def click(self) -> None:
        self.setChecked(not self._checked)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.click()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(e)


class StageTimeline(QWidget):
    """The stages as a vertical timeline: a circle per stage and a line between them."""
    ROW, NOTE, R, X = 30, 16, 9, 14

    def __init__(self, steps: list[dict]):
        super().__init__()
        self.steps = steps
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumHeight(self._height())

    def _height(self) -> int:
        return sum(self.ROW + (self.NOTE if s.get("note") else 0) for s in self.steps) + 4

    def sizeHint(self):
        return QSize(400, self._height())

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        base = QFont(self.font())
        bold = QFont(base)
        bold.setBold(True)
        small = QFont(base)
        small.setPointSizeF(base.pointSizeF() * 0.85)
        ys, y = [], 2
        for s in self.steps:
            ys.append(y + self.ROW / 2)
            y += self.ROW + (self.NOTE if s.get("note") else 0)
        for i in range(len(ys) - 1):  # the line between the circles
            done = self.steps[i].get("status") == "done"
            p.setPen(QPen(QColor(C["green"] if done else C["line"]), 2))
            p.drawLine(QPointF(self.X, ys[i] + self.R + 2), QPointF(self.X, ys[i + 1] - self.R - 2))
        width = self.width()
        for s, cy in zip(self.steps, ys):
            st = s.get("status", "pending")
            self._circle(p, QPointF(self.X, cy), st)
            p.setFont(bold if st in ("active", "waiting") else base)
            p.setPen(QColor(C["faint"] if st == "pending" else C["text"]))
            text = f"{s.get('n')}.  {s.get('name', '')}"
            fm = QFontMetrics(p.font())
            x = self.X + self.R + 14
            p.drawText(QPointF(x, cy + fm.ascent() / 2 - 1), text)
            x += fm.horizontalAdvance(text) + 10
            for tag, fg, bg in (("gate", C["amber"], C["amber_bg"]) if s.get("gate") else (None, None, None),
                                ("now", C["accent"], C["accent_soft"]) if st == "active" else (None, None, None),
                                ("waits for you", C["amber"], C["amber_bg"]) if st == "waiting" else (None, None, None)):
                if not tag:
                    continue
                p.setFont(small)
                sfm = QFontMetrics(small)
                w = sfm.horizontalAdvance(tag) + 14
                rect = QRectF(x, cy - 9, w, 18)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(bg))
                p.drawRoundedRect(rect, 9, 9)
                p.setPen(QColor(fg))
                p.drawText(rect, Qt.AlignCenter, tag)
                x += w + 6
            if s.get("note"):
                p.setFont(small)
                p.setPen(QColor(C["muted"]))
                sfm = QFontMetrics(small)
                note = sfm.elidedText(s["note"], Qt.ElideRight, max(50, width - (self.X + self.R + 14) - 8))
                p.drawText(QPointF(self.X + self.R + 14, cy + self.ROW / 2 + sfm.ascent() - 2), note)

    def _circle(self, p: QPainter, c: QPointF, st: str) -> None:
        r = self.R
        colors = {"done": C["green"], "active": C["accent"], "waiting": C["amber"], "failed": C["red"]}
        if st == "pending":
            p.setPen(QPen(QColor(C["line"]), 2))
            p.setBrush(QColor(C["card"]))
            p.drawEllipse(c, r - 1, r - 1)
            return
        col = QColor(colors.get(st, C["faint"]))
        if st == "active":
            halo = QColor(col)
            halo.setAlpha(60)
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            p.drawEllipse(c, r + 3, r + 3)
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawEllipse(c, r, r)
        pen = QPen(QColor(C["card"]), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        if st == "done":
            path = QPainterPath(QPointF(c.x() - 4, c.y()))
            path.lineTo(c.x() - 1, c.y() + 3)
            path.lineTo(c.x() + 4.5, c.y() - 3.5)
            p.drawPath(path)
        elif st == "failed":
            p.drawLine(QPointF(c.x() - 3.5, c.y() - 3.5), QPointF(c.x() + 3.5, c.y() + 3.5))
            p.drawLine(QPointF(c.x() + 3.5, c.y() - 3.5), QPointF(c.x() - 3.5, c.y() + 3.5))
        elif st == "waiting":
            p.drawLine(QPointF(c.x() - 2, c.y() - 3.5), QPointF(c.x() - 2, c.y() + 3.5))
            p.drawLine(QPointF(c.x() + 2, c.y() - 3.5), QPointF(c.x() + 2, c.y() + 3.5))
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["card"]))
            p.drawEllipse(c, 3, 3)


# ----------------------------------------------------------------------------
# Main window
# ----------------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self, app, icon):
        super().__init__()
        self.app = app
        self.setWindowTitle("Ticket Progress")
        self.setWindowIcon(icon)
        self.resize(1180, 800)
        self.setMinimumSize(760, 520)
        root = QWidget()
        root.setObjectName("page")
        row = QHBoxLayout(root)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(300)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(16, 16, 12, 12)
        sl.setSpacing(12)
        head = QHBoxLayout()
        head.addWidget(label("Ticket Progress", "appTitle"))
        head.addStretch(1)
        hosts = QPushButton("Hosts")
        hosts.setObjectName("flat")
        hosts.setToolTip("Add or change the PCs (this PC and Linux PCs over SSH)")
        hosts.clicked.connect(app.edit_hosts)
        head.addWidget(hosts)
        sl.addLayout(head)
        self.side_scroll = QScrollArea()
        self.side_scroll.setWidgetResizable(True)
        self.side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sl.addWidget(self.side_scroll, 1)
        row.addWidget(side)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        row.addWidget(self.scroll, 1)
        self.setCentralWidget(root)

        self.selected: tuple[str, str] | None = None
        self.detail_data: dict | None = None
        self.detail_key = None
        self.drafts: dict[tuple, dict] = {}
        self.notes: dict[tuple, tuple[str, str]] = {}
        self.show_empty("Choose a ticket on the left.")

    def closeEvent(self, event):
        if self.app.tray and self.app.tray.isVisible():
            event.ignore()
            self.hide()
        else:
            self.app.quit()

    # -- sidebar --
    def rebuild_tree(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(8)
        first = None
        for name in self.app.order:
            status = self.app.status.get(name, "Connecting ...")
            hrow = QHBoxLayout()
            hrow.setSpacing(6)
            hrow.addWidget(StatusDot(C["amber"] if status else C["green"]))
            hrow.addWidget(label(name.upper(), "hostTitle"))
            hrow.addStretch(1)
            lay.addSpacing(4)
            lay.addLayout(hrow)
            if status:
                st = label(status, "hostStatus", wrap=True)
                lay.addWidget(st)
            tickets = self.app.tickets.get(name, [])
            if not tickets and not status:
                lay.addWidget(label("No tickets on this PC.", "small"))
            for t in tickets:
                key = (name, t["id"])
                first = first or key
                c = TicketCard(t, key == self.selected)
                c.clicked.connect(lambda k=key: self.select(*k))
                lay.addWidget(c)
        lay.addStretch(1)
        bar = self.side_scroll.verticalScrollBar().value()
        self.side_scroll.setWidget(w)
        self.side_scroll.verticalScrollBar().setValue(bar)
        if self.selected is None and first:
            self.select(*first)

    def select(self, host: str, tid: str) -> None:
        if (host, tid) != self.selected:
            self.selected = (host, tid)
            self.detail_data, self.detail_key = None, None
            self.show_empty("Loading ...")
            self.rebuild_tree()
        self.app.load_detail(host, tid)

    # -- detail --
    def show_empty(self, text: str) -> None:
        lbl = label(text, "empty")
        lbl.setAlignment(Qt.AlignCenter)
        self.scroll.setWidget(lbl)

    def set_detail(self, host: str, tid: str, data: dict) -> None:
        if self.selected != (host, tid):
            return
        t = data.get("ticket") or {}
        key = (t.get("updated"), data.get("pending"))
        if key == self.detail_key:
            return
        self.detail_data, self.detail_key = data, key
        self.build_detail()

    def build_detail(self) -> None:
        focus = QApplication.focusWidget()
        focus_name = focus.objectName() if focus else ""
        pos = self.scroll.verticalScrollBar().value()
        host, tid = self.selected
        t = self.detail_data["ticket"]
        page = QWidget()
        page.setObjectName("page")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(28, 24, 28, 28)
        outer.setSpacing(16)
        outer.addWidget(self.header_card(host, t))
        att = t.get("attention") or {}
        if att.get("kind") == "blocked":
            f = QFrame()
            f.setObjectName("blocked")
            fl = QVBoxLayout(f)
            fl.setContentsMargins(14, 10, 14, 10)
            fl.addWidget(label("Blocked: " + att.get("message", ""), "err", wrap=True))
            outer.addWidget(f)
        q = open_question(t)
        if q:
            outer.addWidget(self.question_card(host, t, q, self.detail_data.get("pending") or 0))
        st, sl = card()
        sl.addWidget(label("STAGES", "section"))
        sl.addWidget(StageTimeline(t.get("steps") or []))
        outer.addWidget(st)
        if not t.get("finished"):
            outer.addWidget(self.message_card(host, t))
        runs = (t.get("test_runs") or [])[-3:][::-1]
        if runs:
            outer.addWidget(self.runs_card(runs))
        outer.addWidget(self.log_card(t))
        outer.addStretch(1)
        self.scroll.setWidget(page)
        self.scroll.verticalScrollBar().setValue(pos)
        if focus_name:
            w = page.findChild(QWidget, focus_name)
            if w:
                w.setFocus()
                if isinstance(w, QPlainTextEdit):
                    c = w.textCursor()
                    c.movePosition(c.MoveOperation.End)
                    w.setTextCursor(c)

    def header_card(self, host: str, t: dict) -> QFrame:
        f, lay = card()
        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(label(t.get("id", ""), "h1"))
        if t.get("title"):
            sub = label(t["title"], "h1sub", wrap=True)
            top.addWidget(sub, 1)
        else:
            top.addStretch(1)
        for name, key in (("Jira", "jira_url"), ("MR", "mr_url"), ("Pipeline", "pipeline_url")):
            url = t.get(key) or ""
            if url.startswith(("http://", "https://")):
                b = QPushButton(name + " ↗")
                b.setObjectName("link")
                b.setCursor(Qt.PointingHandCursor)
                b.setToolTip(url)
                b.clicked.connect(lambda _=False, u=url: __import__("webbrowser").open(u))
                top.addWidget(b)
        lay.addLayout(top)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        for text in (f"Host: {host}", (t.get("profile") or {}).get("name"), t.get("branch") and f"Branch: {t['branch']}"):
            if text:
                chips.addWidget(label(text, "chip"))
        chips.addStretch(1)
        lay.addLayout(chips)
        steps = t.get("steps") or []
        done = sum(1 for s in steps if s.get("status") == "done")
        n = t.get("current_step") or 0
        now = steps[n - 1]["name"] if 0 < n <= len(steps) else ""
        info = QHBoxLayout()
        info.addWidget(label(("Finished" if t.get("finished") else f"Stage {n} of {len(steps)} · {now}" if n
                              else "Not started"), "muted"))
        info.addStretch(1)
        info.addWidget(label(f"{done}/{len(steps)} done", "small"))
        lay.addLayout(info)
        bar = QProgressBar()
        bar.setTextVisible(False)
        bar.setRange(0, max(1, len(steps)))
        bar.setValue(done)
        bar.setProperty("done", bool(t.get("finished")))
        lay.addWidget(bar)
        if t.get("project_dir"):
            pd = label(t["project_dir"], "small")
            pd.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lay.addWidget(pd)
        return f

    def note_label(self, key: tuple) -> QLabel:
        color, text = self.notes.get(key, ("", ""))
        lbl = label(text, {"ok": "ok", "err": "err"}.get(color, "small"), wrap=True)
        return lbl

    def question_card(self, host: str, t: dict, q: dict, pending: int) -> QFrame:
        key = (host, t["id"], q["id"])
        draft = self.drafts.setdefault(key, {"text": "", "choices": []})
        f, lay = card("attention")
        lay.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label("GATE" if q.get("gate") else "QUESTION", "pillAmber"))
        top.addWidget(label(f"Stage {q.get('stage')} needs your approval" if q.get("gate") and q.get("stage")
                            else "The agent waits for your answer", "muted"))
        top.addStretch(1)
        asked = q.get("asked")
        if asked:
            top.addWidget(label(time.strftime("%H:%M", time.localtime(asked)), "small"))
        lay.addLayout(top)
        text = label(q.get("text", ""), "question", wrap=True)
        text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(text)
        options = []
        for c in q.get("choices") or []:
            b = OptionButton(c["label"], c.get("description") or "", q.get("recommended") == c["label"])
            b.setChecked(c["label"] in draft["choices"])
            b.setProperty("label", c["label"])
            options.append(b)
            lay.addWidget(b)

        def toggled(b, on):
            if on and not q.get("multi"):
                for other in options:
                    if other is not b and other.isChecked():
                        other.setChecked(False)
            draft["choices"] = [x.property("label") for x in options if x.isChecked()]
        for b in options:
            b.toggled.connect(lambda on, b=b: toggled(b, on))
        if q.get("multi"):
            lay.addWidget(label("You can choose more than one.", "small"))
        area = QPlainTextEdit(draft["text"])
        area.setObjectName(f"answer-{q['id']}")
        area.setPlaceholderText('What must change? Needed for "Request changes".' if q.get("gate")
                                else "Write an answer (optional when you choose)")
        area.setFixedHeight(84)
        area.textChanged.connect(lambda: draft.__setitem__("text", area.toPlainText()))
        lay.addWidget(area)
        row = QHBoxLayout()
        send = QPushButton("Send decision" if q.get("gate") else "Send answer")
        send.setObjectName("primary")
        send.setCursor(Qt.PointingHandCursor)
        note = self.note_label((host, t["id"], "answer"))

        def do_send():
            send.setEnabled(False)
            self.notes[(host, t["id"], "answer")] = ("", "Sending ...")
            note.setText("Sending ...")
            self.app.send(host, t["id"], "answer", {"question": q["id"], "choices": draft["choices"],
                                                     "text": draft["text"]})
        send.clicked.connect(do_send)
        row.addWidget(send)
        row.addSpacing(8)
        row.addWidget(note, 1)
        if pending:
            row.addWidget(label(f"{pending} answer(s) not read by the agent yet", "small"))
        lay.addLayout(row)
        return f

    def message_card(self, host: str, t: dict) -> QFrame:
        key = (host, t["id"], "message")
        draft = self.drafts.setdefault(key, {"text": ""})
        f, lay = card()
        lay.addWidget(label("MESSAGE TO THE AGENT", "section"))
        area = QPlainTextEdit(draft["text"])
        area.setObjectName("message")
        area.setPlaceholderText("The agent gets it at its next ticket step.")
        area.setFixedHeight(70)
        area.textChanged.connect(lambda: draft.__setitem__("text", area.toPlainText()))
        lay.addWidget(area)
        row = QHBoxLayout()
        send = QPushButton("Send message")
        send.setCursor(Qt.PointingHandCursor)
        note = self.note_label((host, t["id"], "message"))

        def do_send():
            if not area.toPlainText().strip():
                return
            self.notes[(host, t["id"], "message")] = ("", "Sending ...")
            note.setText("Sending ...")
            self.app.send(host, t["id"], "message", {"text": area.toPlainText(), "stage": t.get("current_step") or None})
        send.clicked.connect(do_send)
        row.addWidget(send)
        row.addSpacing(8)
        row.addWidget(note, 1)
        lay.addLayout(row)
        return f

    def runs_card(self, runs: list[dict]) -> QFrame:
        f, lay = card()
        lay.addWidget(label("TEST RUNS (BY THE SERVER)", "section"))
        for r in runs:
            ok = r.get("passed")
            head = QHBoxLayout()
            pill = label("PASSED" if ok else "FAILED")
            pill.setStyleSheet(f"background: {C['green_soft'] if ok else C['red_soft']}; color: {C['green'] if ok else C['red']};"
                               "border-radius: 9px; padding: 2px 9px; font-size: 8pt; font-weight: 700;")
            head.addWidget(pill)
            head.addWidget(label(f"exit {r.get('exit')} · {r.get('seconds')} s · stage {r.get('step')} · "
                                 f"{time.strftime('%d %b %H:%M', time.localtime(r.get('at') or 0))}", "small"))
            head.addStretch(1)
            lay.addLayout(head)
            cmd = label(r.get("command", ""), "muted", wrap=True)
            cmd.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lay.addWidget(cmd)
            out = QPlainTextEdit("\n".join((r.get("output") or "").splitlines()[-15:]))
            out.setObjectName("code")
            out.setReadOnly(True)
            out.setFixedHeight(120)
            lay.addWidget(out)
        return f

    def log_card(self, t: dict) -> QFrame:
        f, lay = card()
        lay.addWidget(label("LOG", "section"))
        lines = []
        for x in (t.get("log") or [])[-40:][::-1]:
            color = {"warn": C["amber"], "error": C["red"]}.get(x.get("level"), C["text"])
            lines.append(f"<span style='color:{C['faint']}'>{time.strftime('%H:%M:%S', time.localtime(x.get('at') or 0))}</span>"
                         f"&nbsp;&nbsp;<span style='color:{color}'>{esc(x.get('text', ''))}</span>")
        log = label("<br>".join(lines) or "Nothing yet.", "", wrap=True, rich=True)
        log.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(log)
        return f

    def sent(self, host: str, tid: str, kind: str, error: str) -> None:
        if kind == "detail":
            return
        if error:
            self.notes[(host, tid, kind)] = ("err", error)
        else:
            self.notes[(host, tid, kind)] = ("ok", "Sent. The agent reads it at its next step.")
            for k in list(self.drafts):
                if k[:2] == (host, tid) and ((k[2] == "message") == (kind == "message")):
                    self.drafts[k] = {"text": "", "choices": []}
        if self.selected == (host, tid) and self.detail_data:
            self.build_detail()
