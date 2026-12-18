"""Optional practice on Profile. No Steam link, provider key or network call is needed."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QProgressBar, QSizePolicy, QVBoxLayout, QWidget

from ..i18n import tr
from ..knowledge import cards, games, progress, training
from . import theme
from .widgets import Card, button, label, set_button


def _choices(values):
    box = QComboBox()
    box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    for text, data in values:
        box.addItem(text, data)
    return box


def _rate(hits, n):
    if not n:
        return "—"
    lo, hi = training.interval(hits, n)
    return f"{hits}/{n}   ·   {round(100 * hits/n)}%   ({lo}–{hi}%)"


def phases():
    return tr("Baseline"), tr("Guided"), tr("On your own")


def role_name(queue, role):
    return (tr("Turbo") if queue == "turbo" else tr("Normal")) + "  ·  " + (
        tr("Cores") if role == "core" else tr("Supports"))


def goal(key, target):
    if key == "lh10":
        return tr("{n} last hits by {time}", n=target, time="10:00")
    return (tr("At most one death by {time}", time="10:00") if target == 1
            else tr("At most {n} deaths by {time}", n=target, time="10:00"))


class TrainingCard(Card):
    changed = Signal(bool)

    def __init__(self, path=None, cache_dir=None):
        super().__init__(accent=theme.GREEN, spacing=10)
        self.path, self.cache_dir = path, cache_dir
        self.plan = None
        self._book = {}
        self._layout = None
        self._editing = False
        head = QHBoxLayout()
        head.addWidget(label(tr("Practice blocks").upper(), "section", wrap=True), 1)
        self.action = button(tr("Set up"))
        self.action.clicked.connect(self._act)
        head.addWidget(self.action)
        self.body.addLayout(head)
        self.note = label("", "muted", wrap=True)
        self.body.addWidget(self.note)
        self.form = QWidget()
        self.fields = QGridLayout(self.form)
        self.fields.setContentsMargins(0, 0, 0, 0)
        self.fields.setSpacing(8)
        self.queue = _choices([(role_name(m, r), f"{m}/{r}") for m in ("normal", "turbo")
                               for r in ("core", "support")])
        self.habit = _choices([])
        self.target = _choices([])
        self.size = _choices([(f"3 × {n}  ·  {3*n} {tr('Games')}", n) for n in training.SIZES])
        self.rows = []
        for name, field in [(tr("Game mode"), self.queue), (tr("The goal"), self.habit),
                            (tr("10:00"), self.target), (tr("Games"), self.size)]:
            field.setAccessibleName(name)
            self.rows.append((label(name, "muted", wrap=True), field))
        self.body.addWidget(self.form)
        self.queue.currentIndexChanged.connect(self._defaults)
        self.habit.currentIndexChanged.connect(self._targets)
        self.track = QWidget()
        self.grid = QGridLayout(self.track)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(10)
        self.panels = []
        for i, name in enumerate(phases()):
            pane = QWidget()
            parts = QVBoxLayout(pane)
            parts.setContentsMargins(0, 5, 0, 5)
            title = label(f"0{i+1}   {name.upper()}", "section", wrap=True)
            bar = QProgressBar()
            bar.setFixedHeight(4)
            bar.setTextVisible(False)
            bar.setAccessibleName(name)
            main = label("", wrap=True)
            main.setStyleSheet("font-size: 12pt; font-weight: 650;")
            info = label("", "muted", wrap=True)
            parts.addWidget(title)
            parts.addWidget(bar)
            parts.addWidget(main)
            parts.addWidget(info)
            parts.addStretch()
            self.panels.append((pane, title, main, info, bar))
        self.body.addWidget(self.track)
        self.summary = label("", wrap=True)
        self.body.addWidget(self.summary)
        self.bottom = QGridLayout()
        self.hint = label("", "muted", wrap=True)
        self.start = button(tr("Start practice"), "primary")
        self.start.clicked.connect(self._start)
        self.body.addLayout(self.bottom)
        self.hide()

    def _defaults(self):
        if not self.queue.currentData():
            return
        mode, role = self.queue.currentData().split("/")
        board = progress.scoreboard(self._book.get("games", []), mode, role)
        self.suggested = board.drill
        self.habit.blockSignals(True)
        self.habit.clear()
        self.habit.addItem(tr("The minimap habit"), "deaths10")
        self.habit.addItem(tr("When to trade"), "trade")
        if role == "core":
            self.habit.addItem(tr("Last hits at 10:00"), "lh10")
        if board.drill:
            self.habit.setCurrentIndex(self.habit.findData(board.drill.key))
        self.habit.blockSignals(False)
        self._targets()

    def _targets(self):
        farm = self.habit.currentData() == "lh10"
        caption = tr("Last hits at 10:00") if farm else tr("Deaths by 10:00")
        self.rows[2][0].setText(caption)
        self.target.setAccessibleName(caption)
        self.target.clear()
        for n in range(1, 201) if farm else range(11):
            self.target.addItem(f"{'≥' if farm else '≤'}  {n}", n)
        n = self.suggested.target if self.suggested and (self.suggested.key == "lh10") == farm else (
            40 if farm else 1)
        self.target.setCurrentIndex(max(0, self.target.findData(n)))

    def _act(self):
        if self.plan:
            if not games.set_practice(None, self.path):
                self.hint.setText(tr("Could not save practice."))
                return
            self._editing = False
        else:
            self._editing = not self._editing
        self.refresh()

    def _start(self):
        patch, released = cards.current_patch(self.cache_dir)
        if not patch or not released:
            self.hint.setText(tr("Waiting for current patch data."))
            return
        m, r = self.queue.currentData().split("/")
        key = self.habit.currentData()
        p = training.plan(m, r, patch, "deaths10" if key == "trade" else key, self.target.currentData(),
                          self.size.currentData(), cue="trade" if key == "trade" else "")
        if not games.set_practice(p, self.path):
            self.hint.setText(tr("Could not save practice."))
            return
        self._editing = False
        self.refresh()

    def refresh(self, enabled=True):
        self.setVisible(enabled)
        if not enabled:
            self._book, self.plan, self._editing = {}, None, False
            return
        self._book = games.load(self.path)
        p = self._book.get("training")
        self.plan = p if training.valid(p) else None
        self.changed.emit(bool(self.plan))
        editing = self._editing and not self.plan
        self.track.setVisible(bool(self.plan))
        self.form.setVisible(bool(editing))
        self.start.setVisible(bool(editing))
        self.hint.setVisible(bool(self.plan or editing))
        self.summary.setVisible(bool(self.plan))
        if self.plan:
            self._results()
        else:
            self.note.setText(tr("Play three blocks. Only the middle block adds two practice cues when safe. "
                                 "Safety calls stay on."))
            set_button(self.action, tr("Back") if editing else tr("Set up"))
            if editing:
                if not self.habit.count():
                    board = progress.scoreboard(self._book["games"])
                    self.queue.setCurrentIndex(max(0, self.queue.findData(f"{board.mode}/{board.role}")))
                    self._defaults()
                self.hint.setText("   /   ".join(phases()) + "   ·   " + tr("Local matches only"))
        self._place()

    def _results(self):
        p = self.plan
        patch, released = cards.current_patch(self.cache_dir)
        set_button(self.action, tr("End practice"))
        above = role_name(p["mode"], p["role"]) + f'   ·   {p["patch"]}   ·   ' + goal(p["key"], p["target"])
        self.note.setText(above)
        data = training.results(self._book)
        total = sum(x.n for x in data)
        active = total // p["size"]
        for i, (result, (_, title, main, info, bar)) in enumerate(zip(data, self.panels)):
            color = theme.GREEN if i < active else theme.BRAND if i == active else theme.MUTED
            bar.setStyleSheet(f"QProgressBar {{border:0; background:{theme.BORDER_STRONG};}} "
                              f"QProgressBar::chunk {{background:{color};}}")
            bar.setRange(0, p["size"])
            bar.setValue(result.n)
            title.setStyleSheet(f"color:{color};")
            title.setText(f'{i+1:02}   {phases()[i].upper()}   ·   {result.n}/{p["size"]}')
            main.setText(f"{tr('Goal met')}   {_rate(result.goals, result.n)}")
            lines = [f"{tr('Win rate')}   {_rate(result.wins, result.n)}"]
            if result.n:
                metric = tr("Deaths by 10:00") if p["key"] == "deaths10" else tr("Last hits at 10:00")
                lines.extend([f"{metric}   {result.total / result.n:.1f}",
                              f"{tr('Voice')}   {result.voices}   ·   {tr('Cut-ins')}   {result.interruptions}",
                              f"{tr('Practice cues')}   {result.cues}/{result.offers}"])
            info.setText("\n".join(lines))
        if active == 3:
            text = (tr("On your own") + f"   {data[2].goals}/{data[2].n}     ·     "
                    + tr("Baseline") + f"   {data[0].goals}/{data[0].n}")
        elif patch != p["patch"] or not released:
            text = tr("Practice paused. Check the game patch.")
        else:
            text = f'{tr("NEXT")}    {phases()[active]}   ·   {training.instruction(p)}'
        self.summary.setText(text)
        self.hint.setText(tr("95% ranges are estimates. Small samples cannot show cause."))
        if active < 3 and not total:
            self.hint.setText(tr("Set Game mode in Settings before playing. Doty needs a clear role and a full game."))
        if active and not data[1].cues and data[1].n:
            self.hint.setText(self.hint.text() + " " + tr("No practice cues played. Check voice settings."))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._place()

    def _place(self):
        cols = 3 if self.width() >= 850 else 1
        fields = 4 if self.width() >= 800 else 2 if self.width() >= 420 else 1
        if self._layout == (cols, fields):
            return
        self._layout = cols, fields
        self.bottom.removeWidget(self.hint)
        self.bottom.removeWidget(self.start)
        self.bottom.addWidget(self.hint, 0, 0)
        self.bottom.setColumnStretch(0, 1)
        self.bottom.addWidget(self.start, int(fields < 4), int(fields == 4))
        for i, (widget, *_) in enumerate(self.panels):
            self.grid.removeWidget(widget)
            self.grid.addWidget(widget, i // cols, i % cols)
            self.grid.setColumnStretch(i, int(i < cols))
        for i, (caption, field) in enumerate(self.rows):
            for k, w in enumerate((caption, field)):
                self.fields.removeWidget(w)
                self.fields.addWidget(w, 2*(i // fields)+k, i % fields)
            self.fields.setColumnStretch(i, int(i < fields))
