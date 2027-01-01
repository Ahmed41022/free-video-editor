"""Building the window: the bar at the top, the files, the picture, the tools, the timeline, and
the signals between them."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QFont, QFontMetrics, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy,
    QSplitter, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from ... import APP_NAME
from ...i18n import N_, tr, trc
from .. import icons
from ..inspector import Inspector
from ..parts import (Messages, SpinBox, icon_button, lead, repolish, segments, tool_button, )
from ..player import VideoView
from ..queue_panel import QueuePanel, show_in_folder
from ..timeline import Timeline
from .items import MediaList

PANEL_WIDTH = 382  # the open tool; it may be made wider
STRIP_WIDTH = 188  # the files
RAIL_WIDTH = 88
# Below this width the open tool takes the place of the files.
NARROW = 1180
ROOMY = 1340  # from this width on there is room for more words
LOW = 700  # below this height the tools sit closer together

# The tools at the edge: key, picture, name, what is there.
TOOLS = (
    ("shape", "crop", N_("Shape"), N_("Shape, crop, zoom, turn and mirror")),
    ("picture", "palette", N_("Picture"), N_("Light, color, looks, sharpness, steadying, fades")),
    ("text", "text", N_("Text"), N_("Text and a logo on the video")),
    ("captions", "captions", N_("Captions"), N_("Captions from the speech or from a file")),
    ("sound", "volume", N_("Sound"), N_("Volume, music, your voice, noise, sound tracks")),
    ("speed", "speed", N_("Speed"), N_("Slow motion, fast forward, backwards")),
)


class LayoutMixin:
    """The window's widgets."""

    _name_room = 260  # pixels for the name of the work in the top bar

    def _build(self) -> None:
        self._make_actions()
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_top_bar())

        self.view = VideoView()
        self.inspector = Inspector()
        upper = QWidget()
        row = QHBoxLayout(upper)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.top_split = QSplitter(Qt.Orientation.Horizontal)
        self.top_split.addWidget(self._build_strip())
        self.top_split.addWidget(self._build_picture())
        self.top_split.addWidget(self._build_panel())
        for index, stretch in enumerate((0, 1, 0)):
            self.top_split.setStretchFactor(index, stretch)
        self.top_split.setSizes([STRIP_WIDTH, 1000, PANEL_WIDTH])
        self.top_split.setChildrenCollapsible(False)
        row.addWidget(self.top_split, 1)
        row.addWidget(self._build_rail())

        self.main_split = QSplitter(Qt.Orientation.Vertical)
        self.main_split.addWidget(upper)
        self.main_split.addWidget(self._build_timeline())
        self.main_split.setStretchFactor(0, 1)
        self.main_split.setStretchFactor(1, 0)
        self.main_split.setSizes([640, 200])
        self.main_split.setChildrenCollapsible(False)
        outer.addWidget(self._build_stack(), 1)
        self.setCentralWidget(root)
        self.setMinimumSize(QSize(900, 560))

        self.messages = Messages(root, self.view)
        self.setStatusBar(self.messages)
        self._build_update_banner()
        self._build_menus()
        self._build_exports()
        self.show_tool("shape")
        self.refresh_icons()

    # ----- the top bar

    def _make_actions(self) -> None:
        """What the menu, the shortcuts and the search can do."""

        def action(text: str, icon: str, slot, shortcut=None, tip: str = "") -> QAction:
            act = QAction(text, self)
            act.setData(icon)
            act.triggered.connect(slot)
            if shortcut:
                act.setShortcut(QKeySequence(shortcut))
            act.setToolTip(
                f"{tip or text} ({QKeySequence(shortcut).toString()})" if shortcut else (
                    tip or text))
            self.addAction(act)
            return act

        self.home_action = action(tr("Start page"), "home", self.show_home)
        self.add_action = action(tr("Add files"), "add", self.choose_files, "Ctrl+O")
        self.folder_action = action(tr("Add folder"), "folder", self.choose_folder)
        self.remove_action = action(
            trc("toolbar", "Remove"), "trash", self.remove_selected,
            tip=tr("Take the selected files out of this work. The files themselves stay."))
        self.undo_action = self.undo_stack.createUndoAction(self, tr("Undo"))
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo_action.setData("undo")
        self.redo_action = self.undo_stack.createRedoAction(self, tr("Redo"))
        self.redo_action.setShortcuts([QKeySequence.StandardKey.Redo, QKeySequence("Ctrl+Y")])
        self.redo_action.setData("redo")
        self.addActions([self.undo_action, self.redo_action])
        self.frame_action = action(
            tr("Save this picture…"), "camera", self.save_frame_image, "Ctrl+Shift+S",
            tip=tr("Save the frame at the playhead as an image, with your edits"))
        self.frame_action.setEnabled(False)
        self.theme_action = action(
            tr("Theme"), "moon", self.toggle_theme, tip=tr("Switch between dark and light"))
        self.search_action = action(
            tr("Find anything"), "search", self.open_search, "Ctrl+K",
            tip=tr("Find any tool or setting by its name"))
        self.settings_action = action(tr("Settings"), "settings", self.open_settings, "Ctrl+,")
        self.save_action = QAction(self)  # nothing to press: work is kept by itself
        self.save_action.setShortcut(QKeySequence("Ctrl+S"))
        self.save_action.triggered.connect(self.say_saved)
        self.addAction(self.save_action)
        self.export_shortcut = action(tr("Export"), "export", self.open_export, "Ctrl+E")
        self.editor_shortcuts: list[QAction] = [self.export_shortcut]
        # What only makes sense with files open: not offered on the start page.
        self.editor_only_actions = [
            self.remove_action, self.undo_action, self.redo_action, self.frame_action
        ]

    def _build_top_bar(self) -> QWidget:
        bar = self.top_bar = QWidget()
        bar.setFixedHeight(52)
        whole = QHBoxLayout(bar)
        whole.setContentsMargins(10, 0, 12, 0)
        whole.setSpacing(6)
        # What is at either side gets the same room, so that the search stays in the middle.
        self.bar_start, self.bar_end = QWidget(), QWidget()
        row = QHBoxLayout(self.bar_start)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.menu_button = icon_button("menu", tr("Menu"))
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        row.addWidget(self.menu_button)
        self.undo_button, self.redo_button = icon_button("undo", ""), icon_button("redo", "")
        for button, act in ((self.undo_button, self.undo_action), (self.redo_button,
                                                                   self.redo_action)):
            button.setAutoRaise(True)
            button.clicked.connect(act.trigger)
            row.addWidget(button)
        for signal in (self.undo_stack.canUndoChanged, self.undo_stack.canRedoChanged,
                       self.undo_stack.undoTextChanged, self.undo_stack.redoTextChanged):
            signal.connect(self._sync_undo)
        self._sync_undo()
        self.title_button = QPushButton()
        self.title_button.setObjectName("quiet")
        font = self.title_button.font()
        font.setBold(True)
        self.title_button.setFont(font)
        self.title_button.setToolTip(tr("Give this work another name"))
        self.title_button.clicked.connect(self.rename_project)
        row.addWidget(self.title_button)
        self.save_label = QLabel()  # "Saving…", then "Saved on this PC"
        self.save_label.setObjectName("muted")
        row.addWidget(self.save_label)
        row.addStretch(1)
        whole.addWidget(self.bar_start, 1)
        self.search_button = QPushButton(tr("Find anything") + "    Ctrl+K")
        self.search_button.setProperty("iconName", "search")
        self.search_button.setMinimumWidth(40)
        self.search_button.setAccessibleName(tr("Find anything"))
        self.search_button.setObjectName("search")
        self.search_button.clicked.connect(self.open_search)
        whole.addWidget(self.search_button)
        row = QHBoxLayout(self.bar_end)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addStretch(1)
        whole.addWidget(self.bar_end, 1)
        self.update_slot = QHBoxLayout()
        row.addLayout(self.update_slot)
        self.exports_button = QPushButton()
        self.exports_button.setObjectName("status")
        self.exports_button.hide()
        row.addWidget(self.exports_button)
        self.export_button = QPushButton(tr("Export"))
        self.export_button.setObjectName("primary")
        self.export_button.setToolTip(tr("Choose where the video is going (Ctrl+E)"))
        self.export_button.clicked.connect(self.open_export)
        row.addWidget(self.export_button)
        return bar

    def _sync_undo(self, *_args) -> None:
        for button, act in ((self.undo_button, self.undo_action), (self.redo_button,
                                                                   self.redo_action)):
            button.setEnabled(act.isEnabled())
            button.setToolTip(f"{act.text()} ({act.shortcut().toString()})")
            button.setAccessibleName(act.text())

    # ----- the files

    def _build_strip(self) -> QWidget:
        strip = self.strip = QWidget()
        strip.setMinimumWidth(168)
        strip.setMaximumWidth(320)
        column = QVBoxLayout(strip)
        column.setContentsMargins(12, 4, 8, 10)
        column.setSpacing(8)
        self.separate_button = QPushButton(tr("Separate"))
        self.separate_button.setToolTip(tr("Every file becomes a video of its own"))
        self.one_button = QPushButton(tr("One video"))
        self.one_button.setToolTip(
            tr("All files play one after the other, as one video, in this order"))
        group = self.mode_group = QButtonGroup(self)
        for index, button in enumerate((self.separate_button, self.one_button)):
            button.setCheckable(True)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            group.addButton(button, index)
        self.separate_button.setChecked(True)
        self.mode_bar = segments(self.separate_button, self.one_button)
        column.addWidget(self.mode_bar)
        head = QHBoxLayout()
        self.files_label = QLabel()
        self.files_label.setObjectName("muted")
        self.select_all_button = QPushButton(tr("Select all"))
        self.select_all_button.setObjectName("link")
        self.select_all_button.clicked.connect(self.select_all_files)
        self.files_label.setMinimumHeight(28)  # (the same with and without the button)
        head.addWidget(lead(self.files_label), 1)
        head.addWidget(self.select_all_button)
        column.addLayout(head)
        self.media_list = MediaList(self._media_item)
        self.media_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        column.addWidget(self.media_list, 1)
        self.add_button = QPushButton(tr("Add"))
        self.add_button.setProperty("iconName", "add")
        self.add_button.setToolTip(tr("Add files or a folder (Ctrl+O), or drop them anywhere"))
        self.add_menu = QMenu(self)
        self.add_menu.addActions([self.add_action, self.folder_action])
        self.add_button.setMenu(self.add_menu)
        column.addWidget(self.add_button)
        return strip

    # ----- the picture

    def _build_picture(self) -> QWidget:
        center = self.center = QWidget()
        center.setMinimumWidth(320)
        center.setLayoutDirection(
            Qt.LayoutDirection.LeftToRight)  # time runs left to right in every language
        column = QVBoxLayout(center)
        column.setContentsMargins(8, 4, 8, 8)
        column.setSpacing(8)
        # One row above the picture, only when there is something to say: how many files a change
        # goes to, one clip or the whole video, and the way back to Export.
        above = QWidget()
        row = QHBoxLayout(above)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        row.addStretch(1)
        self.scope_label = QLabel()  # "Changing 3 files"
        self.scope_label.setObjectName("notice")
        self.scope_button = QPushButton(tr("Change only this one"))
        self.scope_button.setObjectName("link")
        self.scope_button.clicked.connect(self.select_only_current)
        self.scope_bar = QWidget()
        scope = QHBoxLayout(self.scope_bar)
        scope.setContentsMargins(0, 0, 0, 0)
        scope.addWidget(self.scope_label)
        scope.addWidget(self.scope_button)
        self.scope_bar.hide()
        row.addWidget(self.scope_bar)
        row.addSpacing(12)
        self.clip_button = QPushButton(tr("Watch this clip"))
        self.whole_button = QPushButton(tr("Watch all"))
        self.whole_group = QButtonGroup(self)
        for index, button in enumerate((self.clip_button, self.whole_button)):
            button.setCheckable(True)
            self.whole_group.addButton(button, index)
        self.clip_button.setChecked(True)
        self.whole_note = QLabel()
        self.whole_note.setObjectName("muted")
        self.whole_bar = QWidget()
        whole = QHBoxLayout(self.whole_bar)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.addWidget(segments(self.clip_button, self.whole_button))
        whole.addWidget(self.whole_note)
        self.whole_bar.hide()
        row.addWidget(self.whole_bar)
        self.continue_button = QPushButton(tr("Continue to export"))
        self.continue_button.setObjectName("primary")
        self.continue_button.clicked.connect(self.continue_export)
        self.continue_button.hide()
        row.addWidget(self.continue_button)
        row.addStretch(1)
        column.addWidget(above)
        column.addWidget(self.view, 1)
        self.shape_bar = self.inspector.shape_bar
        column.addWidget(self.shape_bar, 0, Qt.AlignmentFlag.AlignHCenter)
        return center

    def _build_panel(self) -> QWidget:
        self.panel = QFrame()
        self.panel.setObjectName("panel")
        self.panel.setMinimumWidth(350)
        column = QVBoxLayout(self.panel)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.inspector)
        self.inspector.closeRequested.connect(lambda: self.show_tool(""))
        return self.panel

    def _build_rail(self) -> QWidget:
        rail = self.rail = QWidget()
        column = QVBoxLayout(rail)
        column.setContentsMargins(6, 4, 8, 8)
        column.setSpacing(4)
        self.tool_buttons: dict[str, QToolButton] = {}
        for key, icon, name, tip in TOOLS:
            button = self.tool_buttons[key] = tool_button(icon, tr(name), tr(tip))
            button.clicked.connect(lambda on, key=key: self.show_tool(key if on else ""))
            column.addWidget(button)
        column.addStretch(1)
        font = QFont(self.font())
        font.setPointSizeF(9)
        widest = max(QFontMetrics(font).horizontalAdvance(tr(name)) for _, _, name, _ in TOOLS)
        rail.setFixedWidth(max(RAIL_WIDTH, widest + 30))
        return rail

    def show_tool(self, tool: str) -> None:
        """Open a tool ("" = none): Shape as a bar under the picture, the others as a panel."""
        self.tool, self._tool_aside = tool, ""
        for key, button in self.tool_buttons.items():
            button.setChecked(key == tool)
        self.inspector.window_tool = tool
        self.shape_bar.setVisible(tool == "shape" and self.current is not None)
        if tool == "sound":
            self._show_microphones()
        self.inspector.show_tool("" if tool == "shape" else tool)
        self.panel.setVisible(tool not in ("", "shape"))
        self.view.show_hide_frames(tool == "picture")
        self.view.crop_tool = tool == "shape"
        self.statusBar().clearMessage()
        self._fit_width()

    def _sync_tools(self) -> None:
        """Only the tools that can do something for the file on screen are on."""
        item = self.current
        sound_only = item is not None and item.info is not None and not item.info.has_video
        if item is None or item.error:
            able: tuple = ()
        elif self.whole:
            able = ("sound", )
        elif sound_only:
            able = ("sound", "speed")
        else:
            able = tuple(self.tool_buttons)
        for key, _, _, tip in TOOLS:
            button = self.tool_buttons[key]
            button.setEnabled(key in able)
            button.setToolTip(
                tr("This file has no picture.") if sound_only and key not in able else tr(tip))
        # A tool that can't be used now is put aside, and comes back with a file that it suits.
        if self.tool and self.tool not in able:
            aside = self.tool
            self.show_tool("sound" if sound_only and able else "")
            self._tool_aside = aside
        elif self._tool_aside in able:
            self.show_tool(self._tool_aside)

    def _fit_width(self) -> None:
        """In a narrow window the open panel takes the place of the files, and buttons whose
        picture says enough lose their words. In a low one the tools sit closer together."""
        narrow = self.width() < NARROW
        hide = narrow and self.panel.isVisibleTo(self)
        if hide and self.strip.isAncestorOf(QApplication.focusWidget() or self):
            self.view.setFocus()  # or the next button would get it, with a ring nobody asked for
        self.strip.setVisible(not hide)
        self.search_button.setText("" if narrow else tr("Find anything") + "    Ctrl+K")
        self.search_button.setMinimumWidth(40 if narrow else 300)
        policy = QSizePolicy.Policy
        for side in (self.bar_start, self.bar_end):
            side.setSizePolicy(policy.Preferred if narrow else policy.Ignored, policy.Preferred)
        for button, text in ((self.in_button, tr("Start here")), (self.out_button,
                                                                  tr("End here"))):
            button.setText("" if narrow else text)
            button.setAccessibleName(text)
        room = 260 if self.width() >= 1400 else 140
        if room != self._name_room:
            self._name_room = room
            self._update_title()
        style = Qt.ToolButtonStyle
        self.compare_button.setToolButtonStyle(
            style.ToolButtonIconOnly if narrow else style.ToolButtonTextBesideIcon)
        for button in (self.mark_speed_button, self.mark_hide_button):
            button.setText("" if narrow else button.accessibleName())
        self.inspector.name_shapes(self.width() >= ROOMY, narrow)
        compact = self.height() < LOW
        for button in self.tool_buttons.values():
            if bool(button.property("compact")) != compact:
                button.setProperty("compact", compact)
                repolish(button)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "panel"):
            self._fit_width()

    # ----- the timeline

    def _build_timeline(self) -> QWidget:
        lower = self.lower = QFrame()
        lower.setObjectName("panel")
        lower.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        column = QVBoxLayout(lower)
        column.setContentsMargins(14, 6, 14, 12)
        column.setSpacing(4)
        transport = self.transport = QWidget()
        row = QHBoxLayout(transport)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        def word(icon: str, text: str, tip: str, slot, name: str = "quiet") -> QPushButton:
            button = QPushButton(text)
            button.setObjectName(name)
            button.setProperty("iconName", icon)
            button.setToolTip(tip)
            button.setAccessibleName(text)
            button.clicked.connect(slot)
            left.addWidget(button)
            return button

        self.edit_row = QStackedWidget()
        side = self.cut_row = QWidget()
        left = QHBoxLayout(side)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)
        self.split_button = word(
            "split", tr("Split"), tr("Split at the playhead (S)"), lambda: self.cut_at("split"))
        self.cut_button = word(
            "scissors", tr("Cut out"),
            tr("Cut out the marked part, or the piece under the playhead (X)"), self.cut_out,
            "danger")
        self.in_button = word(
            "mark_in", tr("Start here"), tr("Start the video at the playhead (I)"),
            lambda: self.trim_at_playhead("start"))
        self.out_button = word(
            "mark_out", tr("End here"), tr("End the video at the playhead (O)"),
            lambda: self.trim_at_playhead("end"))
        self.more_button = icon_button("more", tr("More for the timeline"))
        self.more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.photo_label = QLabel(tr("Show this photo for"))
        self.photo_box = SpinBox()
        self.photo_box.setRange(0.5, 60.0)
        self.photo_box.setDecimals(1)
        self.photo_box.setSuffix(" s")
        self.photo_box.setKeyboardTracking(False)
        self.photo_box.valueChanged.connect(self._photo_time_changed)
        left.addWidget(self.photo_label)
        left.addWidget(self.photo_box)
        left.addWidget(self.more_button)
        left.addStretch(1)
        self.edit_row.addWidget(side)
        # What can be done with the part that is marked.
        side = self.mark_row = QWidget()
        left = QHBoxLayout(side)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)
        self.mark_label = QLabel()
        self.mark_label.setObjectName("heading")
        left.addWidget(self.mark_label)
        self.mark_play_button = icon_button("play", tr("Play the marked part"))
        self.mark_play_button.clicked.connect(self.play_marked)
        left.addWidget(self.mark_play_button)
        self.mark_cut_button = word(
            "scissors", tr("Cut out"), tr("Cut out the marked part (X)"), self.cut_out, "danger")
        self.mark_keep_button = word(
            "check", tr("Keep only this"), tr("Cut off everything before and after it"),
            self.keep_marked)
        self.mark_speed_button = word(
            "speed", tr("Speed"), tr("Play the marked part slower or faster"), self.speed_marked)
        self.mark_hide_button = word(
            "hide", tr("Hide something"), tr("Hide a part of the picture during the marked part"),
            self.hide_marked)
        self.mark_close_button = icon_button("close", tr("Forget the mark (Esc)"))
        self.mark_close_button.clicked.connect(lambda: self.timeline.set_mark(None))
        left.addWidget(self.mark_close_button)
        left.addStretch(1)
        self.edit_row.addWidget(side)
        row.addWidget(self.edit_row, 1)

        self.back_button = icon_button("back", tr("Back 5 seconds (J)"))
        self.back_button.clicked.connect(lambda: self.player.step(-5))
        self.play_button = icon_button("play", tr("Play / pause (Space)"))
        self.play_button.setObjectName("play")
        self.play_button.setFixedSize(44, 44)
        self.play_button.setIconSize(QSize(22, 22))
        self.play_button.clicked.connect(self.player.toggle)
        self.forward_button = icon_button("forward", tr("Forward 5 seconds (L)"))
        self.forward_button.clicked.connect(lambda: self.player.step(5))
        for button in (self.back_button, self.play_button, self.forward_button):
            row.addWidget(button)

        side = QWidget()
        right = QHBoxLayout(side)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(4)
        right.addStretch(1)
        self.preview_status = QLabel()  # "Preparing a smooth preview…", while there is one
        self.preview_status.setObjectName("muted")
        right.addWidget(self.preview_status)
        self.time_label = QLabel("0:00.0 / 0:00.0")
        right.addWidget(self.time_label)
        self.mute_button = icon_button("volume", tr("Mute the preview"), checkable=True)
        self.mute_button.clicked.connect(self._preview_mute_toggled)
        right.addWidget(self.mute_button)
        self.compare_button = icon_button(
            "compare", tr("Show the finished picture, as it will be exported (B)"), tr("Result"),
            checkable=True)
        self.compare_button.clicked.connect(self._compare_toggled)
        right.addWidget(self.compare_button)
        self.zoom_out_button = icon_button("minus", tr("Show more of the timeline"))
        self.zoom_fit_button = icon_button("fit", tr("Show the whole timeline"))
        self.zoom_in_button = icon_button("add", tr("Look closer (Ctrl+wheel)"))
        for button in (self.zoom_out_button, self.zoom_fit_button, self.zoom_in_button):
            right.addWidget(button)
        row.addWidget(side, 1)
        column.addWidget(transport)

        self.timeline = Timeline()
        self.zoom_out_button.clicked.connect(lambda: self.timeline.zoom_by(0.5))
        self.zoom_in_button.clicked.connect(lambda: self.timeline.zoom_by(2.0))
        self.zoom_fit_button.clicked.connect(self.timeline.zoom_to_fit)
        column.addWidget(self.timeline, 1)
        return lower

    # ----- the menu

    def _build_menus(self) -> None:
        menu = self.app_menu = QMenu(self)
        menu.addActions([self.home_action, self.add_action, self.folder_action])
        menu.addSeparator()
        self.rename_action = menu.addAction(tr("Rename this work…"), self.rename_project)
        self.new_project_action = menu.addAction(tr("Start something new"), self.new_work)
        menu.addSeparator()
        menu.addActions([self.undo_action, self.redo_action, self.frame_action])
        menu.addSeparator()
        menu.addActions([self.search_action, self.settings_action])
        help_menu = self.help_menu = menu.addMenu(tr("Help"))
        help_menu.addAction(tr("Keyboard shortcuts"), lambda: self.open_settings("keys"))
        help_menu.addAction(tr("Open the log folder"), self.open_log_folder)
        help_menu.addAction(tr("Report a problem…"), self.report_problem)
        help_menu.addSeparator()
        help_menu.addAction(tr("About {app}", app=APP_NAME), self.show_about)
        menu.aboutToShow.connect(self._sync_project_menu)
        self.menu_button.setMenu(menu)

        # Switches that live in Settings; the rest of the window turns them on and off here.
        self.smooth_action = QAction(tr("Smooth previews for large videos"), self)
        self.smooth_action.setCheckable(True)
        self.smooth_action.setChecked(self.smooth_previews)
        self.smooth_action.setToolTip(
            tr(
                "Play a small copy of 4K and other very large videos, so the preview "
                "doesn't stutter. Exports always use the original."))
        self.smooth_action.toggled.connect(self.set_smooth_previews)
        self.show_projects_action = QAction(tr("Show my recent work on the start page"), self)
        self.show_projects_action.setCheckable(True)
        self.show_projects_action.setChecked(True)
        self.show_projects_action.toggled.connect(self.set_show_projects)
        self.updates_action = QAction(tr("Look for new versions"), self)
        self.updates_action.setCheckable(True)
        self.updates_action.setChecked(self.check_updates)
        self.updates_action.setToolTip(
            tr("Once a day, ask GitHub whether a newer version is out. "
               "Nothing else is sent."))
        self.updates_action.toggled.connect(self.set_check_updates)
        self.as_is_action = QAction(tr("Play the selected file as it is"), self)
        self.as_is_action.setCheckable(True)
        self.as_is_action.setEnabled(False)
        self.as_is_action.setToolTip(
            tr(
                "Play the original of this file, not its smooth preview. The smooth preview "
                "being made is paused, and carries on when you turn this off."))
        self.as_is_action.toggled.connect(self._on_as_is_toggled)
        self.auto_update_action = QAction(tr("Get new versions by itself"), self)
        self.auto_update_action.setCheckable(True)
        self.auto_update_action.setToolTip(
            tr(
                "New versions are downloaded in the background. They are installed when you say "
                "so, or when you close the app."))
        self.auto_update_action.toggled.connect(self.set_auto_update)
        self.gpu_action = QAction(tr("Use the graphics card when possible"), self)
        self.gpu_action.setCheckable(True)
        self.gpu_action.toggled.connect(self.set_gpu_choice)

        more = self.more_menu = QMenu(self)
        self.silences_action = more.addAction(tr("Remove silences…"), self.remove_silences)
        self.times_action = more.addAction(tr("Exact times…"), self.open_times)
        more.addSeparator()
        self.restore_all_action = more.addAction(
            tr("Put back all cut parts"), lambda: self.cut_at("restore_all"))
        self.clear_trim_action = more.addAction(
            tr("Bring back the start and end"), self.clear_trim)
        more.aboutToShow.connect(self._sync_more_menu)
        self.more_button.setMenu(more)

    def _sync_project_menu(self) -> None:
        """Only what applies: the editor's entries are left out on the start page."""
        editing = not self.at_home
        for act in (self.home_action, self.rename_action, self.undo_action, self.redo_action,
                    self.frame_action):
            act.setVisible(editing)

    def _sync_more_menu(self) -> None:
        item = self.current
        edit = item.settings.edit if item is not None else None
        sound = bool(item is not None and item.info and item.info.has_audio)
        self.silences_action.setEnabled(sound)
        self.times_action.setEnabled(item is not None)
        self.restore_all_action.setEnabled(bool(edit and edit.keep))
        self.clear_trim_action.setEnabled(
            bool(edit and (edit.start is not None or edit.end is not None)))

    def _build_exports(self) -> None:
        """The list of exports, in a little window under its button."""
        self.queue_panel = QueuePanel(self.queue, self.bridge)
        self.exports_window = QFrame(self, Qt.WindowType.Popup)
        self.exports_window.setObjectName("floating")
        column = QVBoxLayout(self.exports_window)
        column.setContentsMargins(4, 4, 4, 4)
        column.addWidget(self.queue_panel)
        self.exports_button.clicked.connect(self.open_exports)

    # ----- signals

    def _connect(self) -> None:
        self.media_list.currentRowChanged.connect(lambda row: self.select(self._item_at(row)))
        self.media_list.itemSelectionChanged.connect(self._selection_changed)
        self.media_list.model().rowsMoved.connect(self._rows_moved)
        self.media_list.customContextMenuRequested.connect(self._media_menu)
        self.mode_group.idClicked.connect(lambda index: self.set_one_video(index == 1))
        self.whole_group.idClicked.connect(lambda index: self.show_whole(index == 1))
        self.media_list.transitionRequested.connect(self._transition_pressed)
        self.player.frameReady.connect(self.view.set_frame)
        self.view.framePainted.connect(self.player.frame_painted)
        self.player.frame_limit = self._frame_limit
        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.playingChanged.connect(self._on_playing)
        self.player.errorOccurred.connect(self._on_player_error)
        self.timeline.seekRequested.connect(self.player.seek)
        self.timeline.trimChanged.connect(self._timeline_trim)
        self.timeline.trimEditFinished.connect(self._edit_finished)
        self.timeline.keepChanged.connect(self._timeline_keep)
        self.timeline.keepEditFinished.connect(self._edit_finished)
        self.timeline.menuRequested.connect(self._timeline_menu)
        self.timeline.markChanged.connect(self._mark_changed)
        self.timeline.restoreRequested.connect(lambda t: self.cut_at("restore", t))
        self.view.playRequested.connect(self.player.toggle)
        self.view.cropMoved.connect(self._crop_moved)
        self.view.zoomChanged.connect(self._zoom_changed)
        self.view.cropEditFinished.connect(self._edit_finished)
        self.view.overlayPicked.connect(self._overlay_picked)
        self.view.overlayMoved.connect(self._overlay_moved)
        self.view.hideMoved.connect(self._hide_moved)
        self.view.overlayEditFinished.connect(self._edit_finished)
        self.inspector.settingsEdited.connect(self._inspector_edited)
        self.inspector.playheadRequested.connect(self.trim_at_playhead)
        self.inspector.hides.addRequested.connect(self.hide_marked)
        self.inspector.hides.timeRequested.connect(self._hide_time)
        self.inspector.hides.picked.connect(self._show_hide)
        nothing = self.view.nothing
        nothing.setLayoutDirection(
            QApplication.layoutDirection())  # (only the picture never turns)
        nothing.filesRequested.connect(self.choose_files)
        nothing.folderRequested.connect(self.choose_folder)
        nothing.removeRequested.connect(self.remove_current)
        nothing.revealRequested.connect(
            lambda: show_in_folder(self.current.path) if self.current is not None else None)
        self.inspector.voices.recordRequested.connect(self.toggle_recording)
        self.inspector.voices.recordingChanged.connect(self._recording_shown)
        self.inspector.autoCaptionsRequested.connect(self.make_captions)
        self.inspector.editCaptionsRequested.connect(self.edit_captions)
        self.inspector.textSelected.connect(self._text_selected)
        self.inspector.textTimeRequested.connect(self.text_time_at_playhead)
        self.bridge.jobUpdated.connect(self._job_updated)

    def _frame_limit(self) -> int:
        """How many pixels on its longer side a video frame can usefully have: what the preview
        shows, more when it is zoomed in. Bigger frames are shrunk when they arrive."""
        return int(
            max(self.view.width(), self.view.height()) * self.view.devicePixelRatioF() *
            max(self.view.zoom, 1.0))

    def refresh_icons(self) -> None:
        """Draw every picture in the colors of the theme."""
        for act in self.findChildren(QAction):
            if act.data():
                act.setIcon(icons.icon(act.data()))
        special = {
            self.play_button: "pause" if self.player.playing else "play",
            self.mute_button: "mute" if self.mute_button.isChecked() else "volume"
        }
        for button in (*self.findChildren(QToolButton), *self.findChildren(QPushButton)):
            name = special.get(button) or button.property("iconName")
            if not name:
                continue
            tone = {
                "danger": "danger",
                "dangerFill": "window",
                "primary": "accent_text",
                "play": "window",
                "status": "tint_text",
                "statusBad": "danger"
            }.get(button.objectName())
            if button.objectName() == "tool":
                button.setIcon(icons.two_tone(name, "muted", "tint_text"))
                continue
            tint = icons.theme.colors()[tone] if tone else None
            if button.text():
                rtl = button.layoutDirection() == Qt.LayoutDirection.RightToLeft
                button.setIcon(icons.beside_text(name, tint, rtl))
                button.setIconSize(QSize(24, 18))
            else:
                button.setIcon(icons.icon(name, tint))
        self.theme_action.setIcon(icons.icon("sun" if self.theme_mode == "dark" else "moon"))
