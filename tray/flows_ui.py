"""Flow (the Qt app): the Flows tab (the flow profiles of this PC) and the Marketplace tab
(a GitLab repository). Both use the code of the MCP server, so the rules are the same:
ticket_progress_mcp.py (profiles) and flow_market.py (the repository)."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QSize, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QSplitter, QTextBrowser,
    QVBoxLayout, QWidget,
)

import tray_core as core
from tray_ui import C, card, label


def _server_modules():
    """Import ticket_progress_mcp and flow_market: from FLOW_MCP_DIR, the repository (../mcp),
    the installed server folder, or the bundle (the .exe)."""
    here = Path(__file__).resolve().parent
    for d in (os.environ.get("FLOW_MCP_DIR"), here.parent / "mcp", here.parent, Path(core.default_local_mcp()).parent):
        if d and (Path(d) / "ticket_progress_mcp.py").is_file() and str(d) not in sys.path:
            sys.path.insert(0, str(d))
    import flow_market  # noqa: PLC0415
    import ticket_progress_mcp  # noqa: PLC0415
    return ticket_progress_mcp, flow_market


tp, fm = _server_modules()


class Async(QObject):
    """Runs a function in a thread and calls back in the UI thread: (result, error text).
    The signal goes to a slot of this QObject (not to a lambda): so Qt queues the call to the
    UI thread. A lambda would run in the worker thread and change widgets from there."""
    _done = Signal(object, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._done.connect(self._finish)
        self.busy = 0

    @Slot(object, object, object)
    def _finish(self, callback, result, err) -> None:
        callback(result, err)

    def run(self, fn, callback) -> None:
        self.busy += 1

        def work():
            try:
                result, err = fn(), ""
            except (fm.MarketError, tp.ToolError, OSError, ValueError) as e:
                result, err = None, str(e) or type(e).__name__
            self.busy -= 1
            self._done.emit(callback, result, err)
        threading.Thread(target=work, daemon=True).start()


def pill(text: str, kind: str) -> QWidget:
    colors = {"new": (C["accent_soft"], C["accent"]), "installed": (C["green_soft"], C["green"]),
              "different": (C["amber_bg"], C["amber"]), "type": (C["chip"], C["muted"])}
    bg, fg = colors.get(kind, colors["type"])
    lbl = label(text)
    lbl.setStyleSheet(f"background: {bg}; color: {fg}; border-radius: 9px; padding: 2px 9px; "
                      "font-size: 8pt; font-weight: 700;")
    return lbl


def message(parent, title: str, text: str, error: bool = False) -> None:
    (QMessageBox.warning if error else QMessageBox.information)(parent, title, text)


# ----------------------------------------------------------------------------
# Flows tab
# ----------------------------------------------------------------------------

class FlowsTab(QWidget):
    """The flow profiles of this PC: new, duplicate, rename, delete, default, the stage order,
    and the /do-flow word. Stages are edited in the GTK app or with the create-flow skill."""

    def __init__(self, market_tab: "MarketTab | None" = None):
        super().__init__()
        self.market_tab = market_tab
        self.raw: dict = {"profiles": {}, "stages": {}}
        self.selected = ""
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 18, 20, 18)
        row.setSpacing(16)

        left = QVBoxLayout()
        left.addWidget(label("FLOWS ON THIS PC", "section"))
        self.list = QListWidget()
        self.list.setObjectName("flowList")
        self.list.currentItemChanged.connect(self._picked)
        left.addWidget(self.list, 1)
        btns = QHBoxLayout()
        for text, fn in (("New", self.new), ("Duplicate", self.duplicate), ("Delete", self.delete)):
            b = QPushButton(text)
            b.setObjectName(f"flow-{text.lower()}")
            b.clicked.connect(lambda _=False, fn=fn: fn())
            btns.addWidget(b)
        left.addLayout(btns)
        self.folder_label = label("", "small", wrap=True)
        left.addWidget(self.folder_label)
        lw = QWidget()
        lw.setLayout(left)
        lw.setFixedWidth(290)
        row.addWidget(lw)

        f, lay = card()
        lay.setSpacing(10)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)
        self.name = QLineEdit()
        self.name.setObjectName("flowName")
        self.name.setPlaceholderText("The name gives the word of /do-flow")
        self.name.returnPressed.connect(self.save)
        self.desc = QLineEdit()
        self.desc.setObjectName("flowDescription")
        self.default = QCheckBox("Default flow (/do-flow with no flow name)")
        form.addRow("Name", self.name)
        form.addRow("Description", self.desc)
        form.addRow("", self.default)
        lay.addLayout(form)
        cmd = QHBoxLayout()
        self.command = label("", "code")
        self.command.setObjectName("flowCommand")
        self.command.setTextInteractionFlags(Qt.TextSelectableByMouse)
        cmd.addWidget(label("Start it in Claude:", "muted"))
        cmd.addWidget(self.command, 1)
        copy = QPushButton("Copy")
        copy.setObjectName("flat")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.command.text()))
        cmd.addWidget(copy)
        lay.addLayout(cmd)
        lay.addWidget(label("STAGES (drag to change the order)", "section"))
        self.stages = QListWidget()
        self.stages.setObjectName("flowStages")
        self.stages.setDragDropMode(QAbstractItemView.InternalMove)
        self.stages.setDefaultDropAction(Qt.MoveAction)
        lay.addWidget(self.stages, 1)
        add = QHBoxLayout()
        self.library = QComboBox()
        self.library.setObjectName("stageLibrary")
        add.addWidget(self.library, 1)
        for text, fn in (("Add stage", self.add_stage), ("Remove stage", self.remove_stage)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            add.addWidget(b)
        lay.addLayout(add)
        bottom = QHBoxLayout()
        self.status = label("", "small", wrap=True)
        bottom.addWidget(self.status, 1)
        pub = QPushButton("Publish to marketplace")
        pub.clicked.connect(self.publish)
        bottom.addWidget(pub)
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.clicked.connect(self.save)
        bottom.addWidget(save)
        lay.addLayout(bottom)
        self.editor = f
        row.addWidget(f, 1)

        self.watch = QFileSystemWatcher(self)
        self.watch.directoryChanged.connect(lambda _: self.timer.start())
        self.timer = QTimer(self, singleShot=True, interval=300)
        self.timer.timeout.connect(self.reload)
        self.reload()

    # -- data --
    def reload(self) -> None:
        folder = tp.ensure_flows_folder()
        self.raw, problems = tp.read_flows_folder(folder)
        for sub in (folder, folder / "profiles", folder / "stages"):
            if sub.is_dir() and str(sub) not in self.watch.directories():
                self.watch.addPath(str(sub))
        self.folder_label.setText(f"{folder}" + (f"\nProblems: {len(problems)}" if problems else ""))
        self.library.clear()
        for sid, st in sorted(self.raw["stages"].items(), key=lambda x: x[1]["name"].lower()):
            self.library.addItem(f"{st['name']}  ({sid})", sid)
        self.list.blockSignals(True)
        self.list.clear()
        for pid, pr in sorted(self.raw["profiles"].items(), key=lambda x: x[1]["name"].lower()):
            star = "  ★" if pid == self.raw.get("default_profile") else ""
            it = QListWidgetItem(f"{pr['name']}{star}\n/do-flow {tp.flow_word(pr['name'])}")
            it.setData(Qt.UserRole, pid)
            it.setSizeHint(QSize(0, 50))  # two lines with the padding of the theme
            self.list.addItem(it)
            if pid == self.selected:
                self.list.setCurrentItem(it)
        self.list.blockSignals(False)
        if self.selected not in self.raw["profiles"]:
            self.selected = ""
            if self.list.count():
                self.list.setCurrentRow(0)
                return
        self.show_profile()

    def _picked(self, cur, _prev) -> None:
        self.selected = cur.data(Qt.UserRole) if cur else ""
        self.show_profile()

    def show_profile(self) -> None:
        pr = self.raw["profiles"].get(self.selected)
        self.editor.setEnabled(bool(pr))
        if not pr:
            return
        self.name.setText(pr["name"])
        self.desc.setText(pr.get("description") or "")
        self.default.setChecked(self.selected == self.raw.get("default_profile"))
        self.command.setText(f"/do-flow {tp.flow_word(pr['name'])} PROJ-123")
        self.stages.clear()
        for sid in pr["stages"]:
            st = self.raw["stages"].get(sid, {"name": f"{sid} (missing)"})
            it = QListWidgetItem(f"{st['name']}" + ("   · human gate" if st.get("gate") is True else ""))
            it.setData(Qt.UserRole, sid)
            self.stages.addItem(it)
        self.status.setText("")

    def stage_order(self) -> list[str]:
        return [self.stages.item(i).data(Qt.UserRole) for i in range(self.stages.count())]

    def _save_profile(self, pid: str, name: str, stages: list[str], description: str = "", notes: str = "",
                      make_default: bool = False, replace: bool = True) -> str:
        text, err = tp.call_tool("profile_save", {"id": pid, "name": name, "description": description,
                                                  "notes": notes, "stages": stages, "replace": replace,
                                                  "make_default": make_default})
        if err:
            raise tp.ToolError(text)
        return text

    def save(self) -> bool:
        pr = self.raw["profiles"].get(self.selected)
        if not pr:
            return False
        try:
            self._save_profile(self.selected, self.name.text(), self.stage_order(), self.desc.text(),
                               pr.get("notes") or "", make_default=self.default.isChecked())
        except tp.ToolError as e:
            self.status.setText(str(e))
            self.status.setStyleSheet(f"color: {C['red']};")
            return False
        self.reload()
        self.status.setText(f"Saved. Start it with /do-flow {tp.flow_word(self.name.text())} <TICKET>.")
        self.status.setStyleSheet(f"color: {C['green']};")
        return True

    def _new_id_and_name(self, base: str) -> tuple[str, str]:
        name, n = base, 2
        words = {tp.flow_word(p["name"]) for p in self.raw["profiles"].values()}
        while tp.flow_word(name) in words:
            name, n = f"{base} {n}", n + 1
        pid, n = tp.flow_word(name) or "flow", 2
        while pid in self.raw["profiles"]:
            pid, n = f"{tp.flow_word(name)}-{n}", n + 1
        return pid[:64], name

    def new(self) -> None:
        if not self.raw["stages"]:
            return
        pid, name = self._new_id_and_name("New flow")
        first = self.library.currentData() or next(iter(self.raw["stages"]))
        self._save_profile(pid, name, [first], replace=False)
        self.selected = pid
        self.reload()
        self.name.setFocus()
        self.name.selectAll()

    def duplicate(self) -> None:
        pr = self.raw["profiles"].get(self.selected)
        if pr:
            pid, name = self._new_id_and_name(f"{pr['name']} copy")
            self._save_profile(pid, name, list(pr["stages"]), pr.get("description") or "", pr.get("notes") or "",
                               replace=False)
            self.selected = pid
            self.reload()

    def delete(self, confirm: bool = True) -> None:
        pr = self.raw["profiles"].get(self.selected)
        if not pr:
            return
        if confirm and QMessageBox.question(
                self, "Delete flow", f"Delete the flow \"{pr['name']}\"?\n\nThe stages stay in the library. "
                "Tickets that run with it keep their stages.") != QMessageBox.Yes:
            return
        try:
            text = tp.profile_delete(self.selected)
        except tp.ToolError as e:
            message(self, "Delete flow", str(e), error=True)
            return
        self.selected = ""
        self.reload()
        self.status.setText(text)

    def add_stage(self) -> None:
        sid = self.library.currentData()
        if sid:
            it = QListWidgetItem(self.raw["stages"][sid]["name"])
            it.setData(Qt.UserRole, sid)
            self.stages.addItem(it)

    def remove_stage(self) -> None:
        row = self.stages.currentRow()
        if row >= 0 and self.stages.count() > 1:
            self.stages.takeItem(row)

    def publish(self) -> None:
        if self.selected and self.save() and self.market_tab:
            self.market_tab.publish_item("flow", self.selected)


# ----------------------------------------------------------------------------
# Marketplace tab
# ----------------------------------------------------------------------------

class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Marketplace settings")
        self.setMinimumWidth(480)
        cfg = fm.public_config()
        lay = QVBoxLayout(self)
        lay.addWidget(label("The marketplace is a GitLab repository. Publish pushes a branch, opens a merge "
                            "request and merges it into the branch below. The token needs the 'api' scope.",
                            "muted", wrap=True))
        form = QFormLayout()
        self.url = QLineEdit(cfg["gitlab_url"])
        self.project = QLineEdit(cfg["project"])
        self.project.setPlaceholderText("group/flows")
        self.branch = QLineEdit(cfg["branch"])
        self.token = QLineEdit()
        self.token.setObjectName("token")
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("Saved. Leave empty to keep it." if cfg["has_token"] else "glpat-...")
        self.clear = QCheckBox("Remove the saved token")
        self.clear.setVisible(cfg["has_token"])
        form.addRow("GitLab address", self.url)
        form.addRow("Project", self.project)
        form.addRow("Branch", self.branch)
        form.addRow("Access token", self.token)
        form.addRow("", self.clear)
        lay.addLayout(form)
        lay.addWidget(label(f"Saved in {fm.config_path()} (only you can read it).", "small", wrap=True))
        self.error = label("", "err", wrap=True)
        lay.addWidget(self.error)
        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.accepted.connect(self.save)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def values(self) -> dict:
        out = {"gitlab_url": self.url.text(), "project": self.project.text(), "branch": self.branch.text()}
        if self.token.text().strip():
            out["token"] = self.token.text().strip()
        elif self.clear.isChecked():
            out["token"] = ""
        return out

    def save(self) -> None:
        try:
            fm.save_config(self.values())
        except fm.MarketError as e:
            self.error.setText(str(e))
            return
        self.accept()


class PublishDialog(QDialog):
    def __init__(self, parent=None, type_: str = "flow", iid: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Publish to the marketplace")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.type = QComboBox()
        for t in fm.TYPES:
            self.type.addItem(t.capitalize(), t)
        self.item = QComboBox()
        self.item.setObjectName("publishItem")
        self.msg = QLineEdit()
        self.msg.setPlaceholderText("What changed (the commit message)")
        form.addRow("Type", self.type)
        form.addRow("Item", self.item)
        form.addRow("Message", self.msg)
        lay.addLayout(form)
        lay.addWidget(label("A flow takes its stages and the skills of its stages with it.", "small", wrap=True))
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("Publish")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.type.currentIndexChanged.connect(self.fill)
        self.type.setCurrentIndex(fm.TYPES.index(type_))
        self.fill()
        idx = self.item.findData(iid)
        if idx >= 0:
            self.item.setCurrentIndex(idx)

    def fill(self) -> None:
        t = self.type.currentData()
        self.item.clear()
        raw, _ = tp.read_flows_folder(tp.ensure_flows_folder())
        if t == "flow":
            for pid, pr in sorted(raw["profiles"].items()):
                self.item.addItem(f"{pr['name']}  ({pid})", pid)
        elif t == "stage":
            for sid, st in sorted(raw["stages"].items()):
                self.item.addItem(f"{st['name']}  ({sid})", sid)
        else:
            root = fm.skills_root()
            for d in sorted(root.iterdir()) if root.is_dir() else []:
                if (d / "SKILL.md").is_file():
                    self.item.addItem(d.name, d.name)


class ItemCard(QFrame):
    def __init__(self, it: dict, on_install):
        super().__init__()
        self.setObjectName("card")
        self.setProperty("item", f"{it['type']}:{it['id']}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(pill(it["type"].upper(), "type"))
        name = label(it["name"])
        name.setStyleSheet("font-weight: 600; font-size: 11pt;")
        top.addWidget(name)
        top.addWidget(label(it["id"], "small"))
        top.addStretch(1)
        state = it.get("state", "new")
        top.addWidget(pill({"new": "NOT INSTALLED", "installed": "INSTALLED", "different": "CHANGED HERE"}[state],
                           state))
        b = QPushButton({"new": "Install", "installed": "Installed", "different": "Update"}[state])
        b.setObjectName("primary" if state == "new" else "")
        b.setEnabled(state != "installed")
        b.clicked.connect(lambda: on_install(it))
        top.addWidget(b)
        lay.addLayout(top)
        if it.get("description"):
            lay.addWidget(label(it["description"], "muted", wrap=True))
        extra = ""
        if it["type"] == "flow":
            extra = f"/do-flow {tp.flow_word(it['name'])}  ·  stages: {', '.join(it['stages'])}"
            if it.get("skills"):
                extra += f"  ·  skills: {', '.join(it['skills'])}"
        elif it["type"] == "stage":
            extra = (f"skill: {it['skill']}  ·  " if it.get("skill") else "") + ("human gate" if it.get("gate") else "")
        elif it["type"] == "skill":
            files = it.get("files", [])
            extra = f"{len(files)} file{'' if len(files) == 1 else 's'}: {', '.join(files[:6])}"
        if extra.strip(" ·"):
            lay.addWidget(label(extra.strip(" ·"), "small", wrap=True))


class MarketTab(QWidget):
    """Shows the GitLab repository of the marketplace: its README and its flows, stages and
    skills, with Install. Publish sends a local item to the repository."""

    def __init__(self):
        super().__init__()
        self.jobs = Async(self)
        self.data: dict = {}
        self.flows_tab: FlowsTab | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)
        top = QHBoxLayout()
        self.title = label("Marketplace", "h1")
        top.addWidget(self.title)
        self.repo_link = QPushButton("")
        self.repo_link.setObjectName("link")
        self.repo_link.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.data.get("repo", {}).get("url", ""))))
        top.addWidget(self.repo_link)
        top.addStretch(1)
        for text, fn in (("Refresh", self.refresh), ("Publish ...", lambda: self.publish_item("flow", "")),
                         ("Settings", self.settings)):
            b = QPushButton(text)
            b.setObjectName(f"market-{text.split()[0].lower()}")
            b.clicked.connect(lambda _=False, fn=fn: fn())
            top.addWidget(b)
        lay.addLayout(top)
        self.status = label("", "muted", wrap=True)
        lay.addWidget(self.status)
        split = QSplitter(Qt.Vertical)
        self.readme = QTextBrowser()
        self.readme.setOpenExternalLinks(True)
        self.readme.setMaximumHeight(180)
        split.addWidget(self.readme)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        filt = QHBoxLayout()
        self.kind = QComboBox()
        for text, val in (("All", ""), ("Flows", "flow"), ("Stages", "stage"), ("Skills", "skill")):
            self.kind.addItem(text, val)
        self.kind.currentIndexChanged.connect(self.show_items)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.search.textChanged.connect(self.show_items)
        filt.addWidget(self.kind)
        filt.addWidget(self.search, 1)
        bl.addLayout(filt)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        bl.addWidget(self.scroll, 1)
        split.addWidget(body)
        lay.addWidget(split, 1)
        self.show_config()

    def show_config(self) -> None:
        cfg = fm.public_config()
        if cfg["project"]:
            self.repo_link.setText(f"{cfg['project']} @ {cfg['branch']} ↗")
            self.status.setText("Press Refresh to read the repository." if not self.data else self.status.text())
        else:
            self.repo_link.setText("")
            self.status.setText("Set the GitLab project of the marketplace in Settings.")

    def settings(self) -> None:
        if SettingsDialog(self).exec() == QDialog.Accepted:
            self.data = {}
            self.show_config()
            self.refresh()

    def refresh(self) -> None:
        if not fm.public_config()["project"]:
            self.show_config()
            return
        self.status.setText("Reading the repository ...")
        self.jobs.run(fm.catalog, self._loaded)

    def _loaded(self, data, err) -> None:
        if err:
            self.status.setText(err)
            self.status.setStyleSheet(f"color: {C['red']};")
            return
        self.status.setStyleSheet("")
        self.data = data
        head = data["repo"].get("head") or {}
        self.status.setText(f"{len(data['items'])} items on {data['repo']['branch']}"
                            + (f" · last change: {head.get('title', '')} ({head.get('short_id', '')})" if head else "")
                            + (f" · {len(data['problems'])} files cannot be read" if data["problems"] else ""))
        self.readme.setMarkdown(data.get("readme") or "_This repository has no README.md._")
        self.show_items()

    def show_items(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(8)
        kind, q = self.kind.currentData(), self.search.text().strip().lower()
        n = 0
        for it in self.data.get("items", []):
            if kind and it["type"] != kind:
                continue
            if q and q not in f"{it['id']} {it['name']} {it.get('description', '')}".lower():
                continue
            lay.addWidget(ItemCard(it, self.install))
            n += 1
        if not n:
            lay.addWidget(label("Nothing here." if self.data else "", "empty"))
        lay.addStretch(1)
        self.scroll.setWidget(w)

    def install(self, it: dict, replace: bool = False) -> None:
        self.status.setText(f"Installing {it['type']} {it['id']} ...")

        def done(result, err):
            if err:
                message(self, "Install", err, error=True)
            elif not result["ok"] and result.get("conflicts"):
                if QMessageBox.question(self, "Install", result["error"] + "\n\nOverwrite them?") == QMessageBox.Yes:
                    self.install(it, replace=True)
                    return
            else:
                self.status.setText(result.get("text", ""))
            if self.flows_tab:
                self.flows_tab.reload()
            self.refresh()
        self.jobs.run(lambda: fm.install(it["type"], it["id"], replace=replace), done)

    def publish_item(self, type_: str, iid: str) -> None:
        if not fm.public_config()["has_token"]:
            message(self, "Publish", "Add your GitLab token in the Marketplace settings first.", error=True)
            self.settings()
            return
        dlg = PublishDialog(self, type_, iid)
        if dlg.exec() != QDialog.Accepted or not dlg.item.currentData():
            return
        t, i, msg = dlg.type.currentData(), dlg.item.currentData(), dlg.msg.text()
        self.status.setText(f"Publishing {t} {i} ...")

        def done(result, err):
            if err:
                message(self, "Publish", err, error=True)
            else:
                message(self, "Publish", result["text"], error=not result.get("merged") and "Nothing" not in result["text"])
            self.refresh()
        self.jobs.run(lambda: fm.publish(t, i, msg), done)
