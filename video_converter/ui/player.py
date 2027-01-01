"""Video playback and the preview canvas with the interactive crop box."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, QPointF, QRectF, QSizeF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QImage, QMouseEvent, QPainter, QPainterPath, QPen, QTransform,
    QWheelEvent,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QtVideo, QVideoFrame, QVideoSink
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..captions import Logo, TextItem, laid_out, text_box
from ..decoding import force_software_decoding
from ..i18n import tr
from ..timing import Segment, rate_of
from ..video.hide import HideArea
from . import theme
from .nothing import Nothing
from .caption_paint import Caption, draw_caption

log = logging.getLogger(__name__)

# Frames are turned into pictures on the CPU anyway, so the graphics card is never asked to decode
# them. Qt reads this when the first player is made, so it is set as soon as this module is loaded
# (the app sets it even earlier).
force_software_decoding()

ZOOM_MIN, ZOOM_MAX = 1.0, 3.0
WHEEL_MERGE_MS = 600  # wheel turns this close together are one zoom, and one undo step
# seconds a new frame may wait for the previous one to be drawn before it is shown anyway
PAINT_PATIENCE = 0.25
SETTLE_MS = 40  # after frames were skipped, show the newest one this long after the last arrived
# a swap whose new source was never seen loading is finished after this long
SWAP_BACKSTOP_MS = 1000
MIN_FRAME_SIDE = 480  # frames are never shrunk below this many pixels on their longer side


def orient_image(image: QImage, rotate_cw: int, mirror: bool) -> QImage:
    """Rotate `image` clockwise by 0/90/180/270 degrees, then optionally mirror it,
    which is the same order the exporter applies them."""
    if rotate_cw % 360:
        image = image.transformed(QTransform().rotate(rotate_cw % 360))
    if mirror:
        image = image.flipped(Qt.Orientation.Horizontal)
    return image


def turn_share(rect: QRectF, rotate_cw: int, mirror: bool) -> QRectF:
    """Where an area of a picture (as shares of its size) is after `orient_image`."""
    x, y, w, h = rect.getRect()
    for _ in range(rotate_cw % 360 // 90):
        x, y, w, h = 1 - y - h, x, h, w
    return QRectF(1 - x - w if mirror else x, y, w, h)


def turn_share_back(rect: QRectF, rotate_cw: int, mirror: bool) -> QRectF:
    """The other way round."""
    x, y, w, h = rect.getRect()
    if mirror:
        x = 1 - x - w
    return turn_share(QRectF(x, y, w, h), -rotate_cw, False)


def fit_rect(content: QSizeF, bounds: QRectF) -> QRectF:
    """The largest rectangle with `content`'s shape, centered in `bounds`."""
    if content.width() <= 0 or content.height() <= 0:
        return QRectF()
    scale = min(bounds.width() / content.width(), bounds.height() / content.height())
    w, h = content.width() * scale, content.height() * scale
    return QRectF(bounds.center().x() - w / 2, bounds.center().y() - h / 2, w, h)


class Player(QObject):
    """Wraps QMediaPlayer: decodes frames to QImages, keeps playback inside the trim range and
    skips the parts that are cut out."""

    frameReady = Signal(QImage, bool)  # image, whether Qt already applied rotation metadata
    positionChanged = Signal(float)
    durationChanged = Signal(float)
    playingChanged = Signal(bool)
    errorOccurred = Signal(str)

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.media = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.sink = QVideoSink(self)
        self.media.setAudioOutput(self.audio)
        self.media.setVideoOutput(self.sink)
        self.sink.videoFrameChanged.connect(self._on_frame)
        self.media.positionChanged.connect(self._on_position)
        self.media.durationChanged.connect(lambda ms: self.durationChanged.emit(ms / 1000))
        self.media.playbackStateChanged.connect(
            lambda state: self.playingChanged.emit(
                state == QMediaPlayer.PlaybackState.PlayingState))
        self.media.errorOccurred.connect(lambda _e, message: self.errorOccurred.emit(message))
        self.media.mediaStatusChanged.connect(self._on_status)
        self.segments: list[Segment] = []  # what the export keeps; [] = everything
        self._stop_at: Optional[float] = None  # only a marked part is played
        self.rate = 1.0  # of the whole video; a part can have its own on top of it
        self.source: Optional[Path] = None
        # Frames of a preview copy are already upright (ffmpeg turned them when making it),
        # whatever rotation the original file asks for.
        self.upright = False
        self._resume: Optional[tuple[
            int, bool, bool]] = None  # position (ms), playing, upright: set while swapping
        self._new_source_loading = False
        self._pending_seek: Optional[
            int] = None  # a position (ms) asked for before the file finished loading
        # How big a picture the view can use, in pixels on the longer side (None = no limit):
        # bigger frames are shrunk as they arrive, which saves the work of rotating and drawing
        # pixels nobody sees.
        self.frame_limit: Optional[Callable[[], int]] = None
        self.dropped = 0  # frames skipped because the previous one wasn't drawn yet
        self._awaiting_paint = False  # a frame was handed to the view and hasn't been drawn
        self._last_delivery = 0.0
        self._converting = False
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(SETTLE_MS)
        self._settle.timeout.connect(self._show_newest)
        self._swap_watch = QTimer(self)
        self._swap_watch.setSingleShot(True)
        self._swap_watch.setInterval(SWAP_BACKSTOP_MS)
        self._swap_watch.timeout.connect(self._check_swap)

    @property
    def playing(self) -> bool:
        if self._resume is not None:
            return self._resume[1]
        return self.media.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    @property
    def position(self) -> float:
        if self._resume is not None:
            return self._resume[0] / 1000
        if self._pending_seek is not None:
            return self._pending_seek / 1000
        return self.media.position() / 1000

    def load(self, path: Optional[Path], upright: bool = False) -> None:
        """Open `path`. `upright` says it is a preview copy, whose frames need no turning."""
        self._resume = None
        self._pending_seek = None
        self._awaiting_paint = False
        # No stop() first: setSource() ends the playback itself, and a stop() on a player that was
        # paused while its file was still loading hangs inside Qt's media backend (the app freezes
        # when files are switched quickly).
        self.source, self.upright = path, upright and path is not None
        self.media.setSource(QUrl.fromLocalFile(str(path)) if path else QUrl())
        if path:
            # Pausing straight away decodes the first frame, so the preview isn't blank.
            self.media.pause()

    def swap_source(self, path: Path, upright: bool) -> None:
        """Carry on from the same moment in another copy of the same video (the preview copy once
        it is ready, or the original again), playing if it was playing."""
        if path == self.source:
            return
        if self._resume is not None:  # swapped again before the last one finished
            self._resume = (self._resume[0], self._resume[1], upright)
        else:
            self._resume = (self.media.position(), self.playing, upright)
        self._new_source_loading = False
        self.source = path
        self.media.setSource(QUrl.fromLocalFile(str(path)))
        self._swap_watch.start()

    def _on_status(self, status: QMediaPlayer.MediaStatus) -> None:
        if (self._pending_seek is not None and self._resume is None and status
                in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia)):
            ms, self._pending_seek = self._pending_seek, None
            self.media.setPosition(ms)
        if self._resume is None:
            return
        # The old source still reports "loaded" for a moment; only what comes after the new one
        # starts loading counts.
        if status == QMediaPlayer.MediaStatus.LoadingMedia:
            self._new_source_loading = True
        elif self._new_source_loading and status in (QMediaPlayer.MediaStatus.LoadedMedia,
                                                     QMediaPlayer.MediaStatus.BufferedMedia):
            self._finish_swap()

    def _finish_swap(self) -> None:
        position, playing, self.upright = self._resume
        self._resume = None
        self.media.setPosition(position)
        if playing:
            self.media.play()
        else:
            self.media.pause()

    def _check_swap(self) -> None:
        """Backstop: Qt sometimes reports the new source as loaded without ever reporting that it
        started loading (so `_on_status` can't tell it from the old one). A moment later the status
        can be trusted."""
        if self._resume is None:
            return
        if self.media.mediaStatus() in (QMediaPlayer.MediaStatus.LoadedMedia,
                                        QMediaPlayer.MediaStatus.BufferedMedia):
            self._finish_swap()
        else:
            self._swap_watch.start()

    def set_segments(self, segments: list[Segment]) -> None:
        self.segments = list(segments)
        self._use_rate(self.position)

    def set_rate(self, rate: float) -> None:
        self.rate = rate
        self._use_rate(self.position)

    def _use_rate(self, t: float) -> None:
        """Play at the speed the export has at `t`."""
        rate = self.rate
        for segment in self.segments:
            if segment[0] - 0.01 <= t and (segment[1] is None or t < segment[1] - 0.01):
                rate *= rate_of(segment)
                break
        rate = min(max(rate, 0.1), 16.0)
        if abs(self.media.playbackRate() - rate) > 1e-6:
            self.media.setPlaybackRate(rate)

    def next_play_position(self, t: float) -> Optional[float]:
        """Where playback continues from `t`: `t` itself inside a kept part, the start of the
        next kept part inside a cut, or None after the last one."""
        for a, b in (tuple(segment)[:2] for segment in self.segments):
            if t < a - 0.05:
                return a
            if b is None or t < b - 0.05:
                return max(t, a)
        return None if self.segments else t

    def play_range(self, a: float, b: float) -> None:
        """Play from `a` and stop at `b`."""
        if self.source is not None:
            self.seek(a)
            self.media.play()
            self._stop_at = b

    def toggle(self) -> None:
        self._stop_at = None
        if self.playing:
            self.media.pause()
            return
        if self.source is None:  # nothing is loaded (a smooth preview is still being made)
            return
        resume = self.next_play_position(self.position)
        if resume is None:  # past the end: start over
            resume = self.segments[0][0]
        if abs(resume - self.position) > 0.01:
            self.seek(resume)
        self.media.play()

    def pause(self) -> None:
        self.media.pause()

    def seek(self, seconds: float) -> None:
        ms = int(max(seconds, 0.0) * 1000)
        if self._resume is not None:  # still swapping: that is where to carry on from
            self._resume = (ms, self._resume[1], self._resume[2])
            return
        if self.source is not None and self.media.mediaStatus() in (
                QMediaPlayer.MediaStatus.NoMedia, QMediaPlayer.MediaStatus.LoadingMedia):
            # Qt drops a position set before the file is loaded: apply it then
            self._pending_seek = ms
            return
        self.media.setPosition(ms)

    def step(self, seconds: float) -> None:
        self.seek(self.position + seconds)

    def set_muted(self, muted: bool) -> None:
        self.audio.setMuted(muted)

    def _on_position(self, ms: int) -> None:
        # the new source starts at 0 for a moment; not a real position
        if self._resume is not None:
            return
        seconds = ms / 1000
        if self._stop_at is not None and self.playing and seconds >= self._stop_at:
            self._stop_at = None
            self.media.pause()
        elif self.playing and self.segments:
            resume = self.next_play_position(seconds)
            if resume is None:
                self.media.pause()
                end = self.segments[-1][1]
                if end is not None:
                    self.seek(end)
            elif resume - seconds > 0.01:
                self.seek(resume)  # jump over a cut
            self._use_rate(max(seconds, resume or 0.0))
        self.positionChanged.emit(seconds)

    def frame_painted(self) -> None:
        """The view drew the picture it was last given, so it can take the next one."""
        self._awaiting_paint = False

    def _on_frame(self, frame: QVideoFrame) -> None:
        # Frames come faster than they can be drawn when the video is big. Skip the ones that
        # arrive before the last was drawn, rather than queueing work; the newest is shown a moment
        # after they stop (see _show_newest).
        if self._awaiting_paint and time.monotonic() - self._last_delivery < PAINT_PATIENCE:
            self.dropped += 1
            self._settle.start()
            return
        self._deliver(frame)

    def _show_newest(self) -> None:
        """Frames were skipped: show the newest one now (asked from the sink, so no frame is kept
        in between)."""
        if self._awaiting_paint and time.monotonic() - self._last_delivery < PAINT_PATIENCE:
            self._settle.start()
            return
        self._deliver(self.sink.videoFrame())

    def _deliver(self, frame: QVideoFrame) -> None:
        """Turn `frame` into a picture for the view. The frame is only used inside this call."""
        if self._converting:
            return
        self._converting = True
        try:
            self._settle.stop()
            if not frame.isValid() or frame.width() <= 0 or frame.height() <= 0:
                return
            image = frame.toImage()
            if image.isNull():
                return
            # toImage() applies the rotation Qt knows about, which it reports either on the
            # frame or (Qt 6.12) on the frame's surface format.
            none = QtVideo.Rotation.None_
            oriented = self.upright or frame.rotation() != none or frame.surfaceFormat().rotation(
            ) != none
        except Exception:  # a frame that can't be read is skipped; the next one may be fine
            log.error("Couldn't read a video frame", exc_info=True)
            return
        finally:
            self._converting = False
        image = self._fit_to_view(image)
        self._awaiting_paint = True
        self._last_delivery = time.monotonic()
        self.frameReady.emit(image, oriented)

    def _fit_to_view(self, image: QImage) -> QImage:
        """`image`, shrunk (never enlarged) to the size the view can show."""
        if self.frame_limit is None:
            return image
        try:
            limit = max(int(self.frame_limit()), MIN_FRAME_SIDE)
        except (TypeError, ValueError, RuntimeError):
            return image
        if max(image.width(), image.height()) <= limit:
            return image
        return image.scaled(
            limit, limit, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.FastTransformation)


class VideoView(QWidget):
    """Shows the current frame oriented like the export, with a draggable,
    resizable crop box. In "after" mode it shows a rendered preview instead."""

    cropMoved = Signal(float, float)  # new pos_x, pos_y (0..1)
    zoomChanged = Signal(float)
    cropEditFinished = Signal()
    overlayPicked = Signal(str, int)  # "text" and its index, or "logo" and 0: pressed on it
    overlayMoved = Signal(
        str, int, float, float)  # kind, index, new x, y (shares of the output frame)
    overlayEditFinished = Signal()
    hideMoved = Signal(
        int, object)  # a hidden area's index and its new place (shares of the source)
    playRequested = Signal()  # a click that is meant for nothing else
    framePainted = Signal()  # the picture was drawn: the player may hand over the next frame

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(320, 200)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)  # the picture is never mirrored
        self.raw: Optional[QImage] = None
        self.raw_is_oriented = False
        self.display_rotation = 0  # from file metadata
        self.user_rotate = 0
        self.mirror = False
        self.after_image: Optional[QImage] = None
        self.show_after = False
        self.nothing = Nothing(self)
        self.nothing.show_state("none")
        # Crop overlay, in oriented source pixels: (frame w, frame h, crop w, crop h, x, y) or None
        self.crop: Optional[tuple[int, int, int, int, int, int]] = None
        self.zoom = 1.0
        self._image: Optional[QImage] = None
        self._drag: Optional[tuple[str, QPointF, float, float, float]] = None
        # Text and logo drawn over the output frame, which they can be dragged around.
        self.texts: list[TextItem] = []
        self.logo = Logo()
        self.caption: Optional[Caption] = None
        self.note = ""
        self.hides: list[HideArea] = []  # parts of the picture to hide
        self.crop_tool = False  # the crop can be moved: only while its tool is open
        self.hide_frames = False  # they can be taken hold of
        self.source_time = 0.0  # the playhead on the source, which decides which of them show
        self._hide_drag: Optional[tuple[int, str, QPointF, QRectF]] = None
        self.out_size: Optional[tuple[int, int]] = None  # the export's width and height
        self.overlay_time: Optional[
            float] = None  # the playhead on the export's timeline; None = cut out
        self.selected: Optional[tuple[str, int]] = None  # ("text", index) or ("logo", 0)
        self.canvas = False  # show the whole output frame even when it is bigger than the picture
        self._logo_cache: Optional[tuple[str, int, QImage]] = None
        self._overlay_drag: Optional[tuple[str, int, QPointF, float, float]] = None
        self._wheel_done = QTimer(
            self, singleShot=True, interval=WHEEL_MERGE_MS, timeout=self.cropEditFinished.emit)

    # ----- state --------------------------------------------------------------

    def clear(self, state: str = "", line: str = "", there: bool = True) -> None:
        """Take the picture away, and say why there is none (see `Nothing`)."""
        self.raw = self._image = self.after_image = None
        self.crop = None
        self.texts, self.out_size, self.selected, self.canvas = [], None, None, False
        self.hides, self.caption = [], None
        if state:
            self.nothing.show_state(state, line, there)
        self.update()

    def set_frame(self, image: QImage, already_oriented: bool = False) -> None:
        self.raw, self.raw_is_oriented = image, already_oriented
        if not self.nothing.isHidden():
            self.nothing.hide()
        self._image = None
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.nothing.setGeometry(self.rect())

    def set_orientation(self, display_rotation: int, user_rotate: int, mirror: bool) -> None:
        if (display_rotation, user_rotate, mirror) != (self.display_rotation, self.user_rotate,
                                                       self.mirror):
            self.display_rotation, self.user_rotate, self.mirror = (
                display_rotation, user_rotate, mirror)
            self._image = None
            self.update()

    def set_crop(self, crop: Optional[tuple[int, int, int, int, int, int]], zoom: float) -> None:
        self.crop, self.zoom = crop, zoom
        self.update()

    def set_after(self, image: Optional[QImage], show: bool) -> None:
        self.after_image, self.show_after = image, show
        self.update()

    def oriented_image(self) -> Optional[QImage]:
        if self._image is None and self.raw is not None:
            base = 0 if self.raw_is_oriented else self.display_rotation
            self._image = orient_image(self.raw, base + self.user_rotate, self.mirror)
        return self._image

    # ----- geometry -----------------------------------------------------------

    def frame_rect(self) -> QRectF:
        """Where the (oriented) frame is drawn in widget coordinates."""
        bounds = QRectF(self.rect()).adjusted(8, 8, -8, -8)
        if self.crop:
            size = QSizeF(self.crop[0], self.crop[1])
        else:
            image = self.oriented_image()
            if image is None:
                return QRectF()
            size = QSizeF(image.width(), image.height())
            if self.canvas and self.out_size:
                bounds = fit_rect(
                    QSizeF(*self.out_size), bounds)  # the picture sits inside the output frame
        return fit_rect(size, bounds)

    @property
    def cropping(self) -> bool:
        """Whether anything is cut off at the sides: the whole picture needs no frame."""
        return bool(self.crop) and (self.crop[2] < self.crop[0] or self.crop[3] < self.crop[1])

    def crop_rect(self) -> Optional[QRectF]:
        if not self.crop:
            return None
        fw, fh, cw, ch, cx, cy = self.crop
        frame = self.frame_rect()
        sx, sy = frame.width() / fw, frame.height() / fh
        return QRectF(frame.left() + cx * sx, frame.top() + cy * sy, cw * sx, ch * sy)

    # ----- text and logo --------------------------------------------------------

    def set_overlays(
            self, texts: list[TextItem], logo: Logo, out_size: Optional[tuple[int, int]],
            time: Optional[float], canvas: bool = False) -> None:
        """Show these texts and this logo over the output frame (`out_size` is the export's width
        and height). `time` is the playhead on the export's timeline, which decides which texts
        show; `canvas` shows the whole output frame, as the export will have it, around a picture
        that doesn't fill it."""
        self.texts, self.logo, self.out_size, self.overlay_time, self.canvas = list(
            texts), logo, out_size, time, canvas
        if self.selected and (self.selected[0] == "text" and self.selected[1] >= len(texts)
                              or self.selected[0] == "logo" and not logo.file):
            self.selected = None
        self.update()

    def set_hides(self, hides: list[HideArea], time: float) -> None:
        self.hides, self.source_time = list(hides), time
        if self.selected and self.selected[0] == "hide" and self.selected[1] >= len(hides):
            self.selected = None
        self.update()

    def set_caption(self, item: Optional[Caption]) -> None:
        """The caption to show now, looking as the export will have it."""
        if item != self.caption:
            self.caption = item
            self.update()

    def set_source_time(self, time: float) -> None:
        if time != self.source_time:
            self.source_time = time
            if self.hides:
                self.update()

    def hide_rects(self) -> list[tuple[int, QRectF]]:
        """The hidden areas to show now (and the selected one): index and place in the window."""
        frame = self.frame_rect()
        if frame.isEmpty() or self.show_after:
            return []
        rects = []
        for n, area in enumerate(self.hides):
            if area.shown_at(self.source_time) or self.selected == ("hide", n):
                share = turn_share(
                    QRectF(area.x, area.y, area.width, area.height), self.user_rotate, self.mirror)
                rects.append(
                    (
                        n,
                        QRectF(
                            frame.left() + share.x() * frame.width(),
                            frame.top() + share.y() * frame.height(),
                            share.width() * frame.width(),
                            share.height() * frame.height())))
        return rects

    def _hide_handle_at(self, point: QPointF) -> Optional[tuple[int, str]]:
        """The hidden area at `point` and what a press there does: "move" or a corner."""
        for n, rect in reversed(self.hide_rects() if self.hide_frames else []):
            if self.selected == ("hide", n):
                for name, corner in (("tl", rect.topLeft()), ("tr", rect.topRight()),
                                     ("bl", rect.bottomLeft()), ("br", rect.bottomRight())):
                    if (point - corner).manhattanLength() <= 14:
                        return n, name
            if rect.contains(point):
                return n, "move"
        return None

    def _drag_hide(self, point: QPointF) -> None:
        index, handle, start, rect = self._hide_drag
        frame, delta = self.frame_rect(), point - start
        new = QRectF(rect)
        if handle == "move":
            new.translate(delta)
            new.moveLeft(min(max(new.left(), frame.left()), frame.right() - new.width()))
            new.moveTop(min(max(new.top(), frame.top()), frame.bottom() - new.height()))
        else:
            x = min(max(point.x(), frame.left()), frame.right())
            y = min(max(point.y(), frame.top()), frame.bottom())
            if "l" in handle:
                new.setLeft(min(x, rect.right() - 12))
            else:
                new.setRight(max(x, rect.left() + 12))
            if "t" in handle:
                new.setTop(min(y, rect.bottom() - 12))
            else:
                new.setBottom(max(y, rect.top() + 12))
        share = QRectF(
            (new.left() - frame.left()) / frame.width(),
            (new.top() - frame.top()) / frame.height(),
            new.width() / frame.width(),
            new.height() / frame.height())
        self.hideMoved.emit(index, turn_share_back(share, self.user_rotate, self.mirror))

    def _paint_hides(self, p: QPainter, image: QImage, frame: QRectF) -> None:
        """What the export will make unreadable, made unreadable here too (drawn simply: the real
        blur is softer)."""
        for n, rect in self.hide_rects():
            area = self.hides[n]
            source = QRectF(
                (rect.left() - frame.left()) / frame.width() * image.width(),
                (rect.top() - frame.top()) / frame.height() * image.height(),
                rect.width() / frame.width() * image.width(),
                rect.height() / frame.height() * image.height()).toAlignedRect().intersected(
                    image.rect())
            if area.mode == "black" or source.isEmpty():
                p.fillRect(rect, QColor("black"))
            else:
                shrink = max(min(source.width(), source.height()) / 7, 1.0)
                small = image.copy(source).scaled(
                    max(round(source.width() / shrink), 2),
                    max(round(source.height() / shrink), 2), Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation)
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, area.mode != "blocks")
                p.drawImage(rect, small)
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

    def show_hide_frames(self, on: bool) -> None:
        """Hidden areas can be moved while their tool is open; at other times they are only
        hidden."""
        self.hide_frames = on
        if not on and self.selected and self.selected[0] == "hide":
            self.selected = None
        self.update()

    def _paint_hide_frames(self, p: QPainter) -> None:
        if not self.hide_frames:
            return
        for n, rect in self.hide_rects():
            chosen = self.selected == ("hide", n)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(
                QPen(
                    QColor(theme.DARK["hidden"] if chosen else "#ffffff"), 2 if chosen else 1,
                    Qt.PenStyle.SolidLine if chosen else Qt.PenStyle.DashLine))
            p.drawRect(rect)
            if chosen:
                p.setBrush(QColor(theme.DARK["hidden"]))
                p.setPen(Qt.PenStyle.NoPen)
                for corner in (rect.topLeft(), rect.topRight(), rect.bottomLeft(),
                               rect.bottomRight()):
                    p.drawEllipse(corner, 5, 5)

    def set_overlay_time(self, time: Optional[float]) -> None:
        if time != self.overlay_time:
            self.overlay_time = time
            self.update()

    def set_selected_overlay(self, selected: Optional[tuple[str, int]]) -> None:
        if selected != self.selected:
            self.selected = selected
            self.update()

    def output_rect(self) -> QRectF:
        """Where the exported frame is drawn: the rendered preview, the crop box, or the
        picture."""
        bounds = QRectF(self.rect()).adjusted(8, 8, -8, -8)
        if self.show_after and self.after_image is not None:
            return fit_rect(QSizeF(self.after_image.size()), bounds)
        if self.crop:
            return self.crop_rect() or QRectF()
        if self.canvas and self.out_size:
            return fit_rect(QSizeF(*self.out_size), bounds)
        return self.frame_rect()

    def _text_shown(self, index: int) -> bool:
        item = self.texts[index]
        if self.overlay_time is None:
            return False
        return item.start <= self.overlay_time and (
            item.end is None or self.overlay_time <= item.end)

    def _text_rect(self, item: TextItem, out: QRectF) -> QRectF:
        """The box a text takes up in widget coordinates, kept inside the frame like ffmpeg keeps
        it."""
        scale = out.height() / self.out_size[1]
        width, height = (v * scale for v in text_box(item, self.out_size))
        left = min(
            max(out.left() + item.x * out.width() - width / 2, out.left()),
            max(out.right() - width, out.left()))
        top = min(
            max(out.top() + item.y * out.height() - height / 2, out.top()),
            max(out.bottom() - height, out.top()))
        return QRectF(left, top, width, height)

    def _logo_image(self) -> QImage:
        path = self.logo.file
        if not path:
            return QImage()
        try:
            stamp = Path(path).stat().st_mtime_ns
        except OSError:
            return QImage()
        if self._logo_cache is None or self._logo_cache[:2] != (path, stamp):
            self._logo_cache = (path, stamp, QImage(path))
        return self._logo_cache[2]

    def _logo_rect(self, out: QRectF) -> Optional[QRectF]:
        image = self._logo_image()
        if image.isNull() or self.out_size is None:
            return None
        logo = self.logo
        width = max(logo.size * out.width(), 4.0)
        height = width * image.height() / image.width()
        margin = logo.margin * out.width()
        if logo.corner == "custom":
            left, top = out.left() + logo.x * out.width() - width / 2, out.top(
            ) + logo.y * out.height() - height / 2
        else:
            vertical, _, horizontal = logo.corner.partition("-")
            left = out.center().x() - width / 2 if logo.corner == "center" else (
                out.left() + margin if horizontal == "left" else out.right() - width - margin)
            top = out.center().y() - height / 2 if logo.corner == "center" else (
                out.top() + margin if vertical == "top" else out.bottom() - height - margin)
        left = min(max(left, out.left()), max(out.right() - width, out.left()))
        top = min(max(top, out.top()), max(out.bottom() - height, out.top()))
        return QRectF(left, top, width, height)

    def overlay_rects(self) -> list[tuple[str, int, QRectF]]:
        """What can be grabbed, bottom to top: the logo, then the texts that show now (and the
        selected one)."""
        out = self.output_rect()
        if out.isEmpty() or self.out_size is None:
            return []
        rects = []
        logo = self._logo_rect(out)
        if logo is not None:
            rects.append(("logo", 0, logo))
        for i, item in enumerate(self.texts):
            if item.text.strip() and (self._text_shown(i) or self.selected == ("text", i)):
                rects.append(("text", i, self._text_rect(item, out)))
        return rects

    def _overlay_at(self, point: QPointF) -> Optional[tuple[str, int, QRectF]]:
        for kind, index, rect in reversed(self.overlay_rects()):
            if rect.adjusted(-4, -4, 4, 4).contains(point):
                return kind, index, rect
        return None

    def _paint_overlays(self, p: QPainter, content: bool) -> None:
        """Draw the texts and the logo (`content`; the rendered preview already has them) and a
        frame around the selected one."""
        out = self.output_rect()
        rects = self.overlay_rects()
        p.save()
        p.setClipRect(out)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for kind, index, rect in rects:
            if content and kind == "logo":
                p.setOpacity(self.logo.opacity)
                p.drawImage(rect, self._logo_image())
                p.setOpacity(1.0)
            elif content:
                self._draw_text(
                    p, self.texts[index], rect, out, 1.0 if self._text_shown(index) else 0.4)
        if content and self.caption is not None and self.out_size and not out.isEmpty():
            draw_caption(p, self.caption, out)
        p.restore()
        for kind, index, rect in rects:
            if self.selected == (kind, index):
                pen = QPen(QColor("#f5b840"))
                pen.setWidthF(1.5)
                pen.setStyle(Qt.PenStyle.DashLine)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(rect.adjusted(-2, -2, 2, 2))

    def _draw_text(
            self, p: QPainter, item: TextItem, rect: QRectF, out: QRectF, opacity: float) -> None:
        """One text, drawn with Qt's own text layout (so Arabic and other scripts join and run the
        right way). The export draws it with ffmpeg; this is the live version while editing."""
        scale = out.height() / self.out_size[1]
        wrapped, _, pixels = laid_out(item, self.out_size)
        font = QFont(item.font)
        font.setPixelSize(max(int(round(pixels * scale)), 1))
        font.setBold(item.bold)
        metrics = QFontMetricsF(font)
        p.setOpacity(opacity)
        if item.box:
            box = QColor(item.box_color)
            box.setAlphaF(item.box_opacity)
            p.fillRect(rect, box)
        lines = wrapped.split("\n")
        pad = (0.3 if item.box else item.outline) * pixels * scale
        inner = rect.adjusted(pad, pad, -pad, -pad)
        for i, line in enumerate(lines):
            width = metrics.horizontalAdvance(line)
            x = {
                "left": inner.left(),
                "right": inner.right() - width
            }.get(item.align,
                  inner.center().x() - width / 2)
            path = QPainterPath()
            path.addText(x, inner.top() + i * metrics.lineSpacing() + metrics.ascent(), font, line)
            if item.outline > 0:
                pen = QPen(QColor(item.outline_color))
                pen.setWidthF(max(2 * item.outline * pixels * scale, 1.0))
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen)
                p.drawPath(path)
            p.fillPath(path, QColor(item.color))
        p.setOpacity(1.0)

    def _handle_at(self, point: QPointF) -> Optional[str]:
        rect = self.crop_rect()
        if rect is None or self.show_after or not self.cropping or not self.crop_tool:
            return None
        for name, corner in (("tl", rect.topLeft()), ("tr", rect.topRight()),
                             ("bl", rect.bottomLeft()), ("br", rect.bottomRight())):
            if (point - corner).manhattanLength() <= 14:
                return name
        return "move" if rect.contains(point) else None

    # ----- mouse --------------------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        grabbed = self._overlay_at(event.position())
        if grabbed is not None:
            kind, index, rect = grabbed
            self.set_selected_overlay((kind, index))
            self.overlayPicked.emit(kind, index)
            out = self.output_rect()
            # Where the middle of it is now, as shares of the frame (a logo in a corner starts from
            # there).
            x, y = (rect.center().x() - out.left()) / out.width(), (rect.center().y() -
                                                                    out.top()) / out.height()
            self._overlay_drag = (kind, index, event.position(), x, y)
            return
        hide = self._hide_handle_at(event.position())
        if hide is not None:
            self.set_selected_overlay(("hide", hide[0]))
            self.overlayPicked.emit("hide", hide[0])
            self._hide_drag = (*hide, event.position(), dict(self.hide_rects())[hide[0]])
            return
        handle = self._handle_at(event.position())
        if handle is None:
            self.playRequested.emit()
            return
        rect = self.crop_rect()
        self._drag = (handle, event.position(), rect.center().x(), rect.center().y(), self.zoom)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._overlay_drag is not None:
            kind, index, start, x, y = self._overlay_drag
            out = self.output_rect()
            delta = event.position() - start
            if not out.isEmpty():
                self.overlayMoved.emit(
                    kind, index, round(min(max(x + delta.x() / out.width(), 0.0), 1.0), 4),
                    round(min(max(y + delta.y() / out.height(), 0.0), 1.0), 4))
            return
        if self._hide_drag is not None:
            self._drag_hide(event.position())
            return
        if self._drag is None and self._overlay_at(event.position()) is not None:
            self.setCursor(Qt.CursorShape.SizeAllCursor)
            return
        hide = self._hide_handle_at(event.position()) if self._drag is None else None
        if hide is not None:
            self.setCursor(
                Qt.CursorShape.SizeAllCursor if hide[1] == "move" else Qt.CursorShape.
                SizeFDiagCursor if hide[1] in ("tl", "br") else Qt.CursorShape.SizeBDiagCursor)
            return
        if self._drag is None:
            handle = self._handle_at(event.position())
            cursor = {
                "move": Qt.CursorShape.SizeAllCursor,
                "tl": Qt.CursorShape.SizeFDiagCursor,
                "br": Qt.CursorShape.SizeFDiagCursor,
                "tr": Qt.CursorShape.SizeBDiagCursor,
                "bl": Qt.CursorShape.SizeBDiagCursor
            }.get(handle or "", Qt.CursorShape.ArrowCursor)
            self.setCursor(cursor)
            return
        handle, start, cx, cy, zoom = self._drag
        delta = event.position() - start
        if handle == "move":
            self._move_center_to(QPointF(cx + delta.x(), cy + delta.y()))
        else:
            # Corner drags resize the box around its center; size maps to zoom.
            rect = self.crop_rect()
            center = rect.center()
            start_half = max(abs(start.x() - cx), 1.0)
            new_half = max(abs(event.position().x() - center.x()), 1.0)
            new_zoom = min(max(zoom * start_half / new_half, ZOOM_MIN), ZOOM_MAX)
            if abs(new_zoom - self.zoom) > 0.005:
                self.zoomChanged.emit(round(new_zoom, 3))

    def mouseReleaseEvent(self, _event: QMouseEvent) -> None:
        if self._overlay_drag is not None:
            self._overlay_drag = None
            self.overlayEditFinished.emit()
        if self._hide_drag is not None:
            self._hide_drag = None
            self.overlayEditFinished.emit()
        if self._drag is not None:
            self._drag = None
            self.cropEditFinished.emit()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self.crop and not self.show_after and self.crop_tool:
            step = 0.1 if event.angleDelta().y() > 0 else -0.1
            target = round(min(max(self.zoom + step, ZOOM_MIN), ZOOM_MAX), 3)
            if target != self.zoom:
                self.zoomChanged.emit(target)
            # The zoom is finished only after the wheel has rested: a run of turns is a single undo
            # step.
            self._wheel_done.start()

    def keyPressEvent(self, event) -> None:
        """Arrow keys move the chosen hidden area or the crop, with Shift they change its size."""
        step = {
            Qt.Key.Key_Left: (-1, 0),
            Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1),
            Qt.Key.Key_Down: (0, 1)
        }.get(event.key())
        grow = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if step is not None and self.move_by_key(*step, grow):
            self._wheel_done.start()
            return
        super().keyPressEvent(event)

    def takes_arrows(self) -> bool:
        """Whether the arrow keys have something to move here."""
        hide = self.selected and self.selected[0] == "hide" and self.hide_frames
        return bool(hide or self.crop_tool and self.cropping and not self.show_after)

    def move_by_key(self, dx: int, dy: int, grow: bool) -> bool:
        if not self.takes_arrows():
            return False
        if self.selected and self.selected[0] == "hide":
            index = self.selected[1]
            area = self.hides[index]
            share = turn_share(
                QRectF(area.x, area.y, area.width, area.height), self.user_rotate, self.mirror)
            if grow:
                share.setWidth(min(max(share.width() + dx * 0.01, 0.02), 1 - share.x()))
                share.setHeight(min(max(share.height() + dy * 0.01, 0.02), 1 - share.y()))
            else:
                share.moveLeft(min(max(share.x() + dx * 0.01, 0.0), 1 - share.width()))
                share.moveTop(min(max(share.y() + dy * 0.01, 0.0), 1 - share.height()))
            self.hideMoved.emit(index, turn_share_back(share, self.user_rotate, self.mirror))
            return True
        if grow:
            zoom = round(min(max(self.zoom + (dy or -dx) * 0.05, ZOOM_MIN), ZOOM_MAX), 3)
            self.zoomChanged.emit(zoom)
        else:
            frame = self.frame_rect()
            self._move_center_to(
                self.crop_rect().center() +
                QPointF(dx * frame.width() * 0.01,
                        dy * frame.height() * 0.01))
        return True

    def _move_center_to(self, center: QPointF) -> None:
        fw, fh, cw, ch, _, _ = self.crop
        frame = self.frame_rect()
        sx, sy = frame.width() / fw, frame.height() / fh
        x = (center.x() - frame.left()) / sx - cw / 2
        y = (center.y() - frame.top()) / sy - ch / 2
        free_x, free_y = fw - cw, fh - ch
        pos_x = min(max(x / free_x, 0.0), 1.0) if free_x > 0 else 0.5
        pos_y = min(max(y / free_y, 0.0), 1.0) if free_y > 0 else 0.5
        self.cropMoved.emit(pos_x, pos_y)

    # ----- painting -----------------------------------------------------------

    def paintEvent(self, _event) -> None:
        self.framePainted.emit()
        c = theme.colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor(c["video_bg"]))

        if self.show_after and self.after_image is not None:
            target = fit_rect(
                QSizeF(self.after_image.size()),
                QRectF(self.rect()).adjusted(8, 8, -8, -8))
            p.drawImage(target, self.after_image)
            self._paint_overlays(p, content=False)
            self._badge(p, tr("Result"))
            return

        image = self.oriented_image()
        if image is None:
            return
        frame = self.frame_rect()
        if self.canvas and self.out_size and not self.crop:
            p.fillRect(self.output_rect(), QColor("black"))
        p.drawImage(frame, image)
        self._paint_hides(p, image, frame)

        rect = self.crop_rect() if self.cropping else None
        if rect is not None:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            shade = QColor(0, 0, 0, 140)
            p.fillRect(
                QRectF(frame.left(), frame.top(), frame.width(),
                       rect.top() - frame.top()), shade)
            p.fillRect(
                QRectF(frame.left(), rect.bottom(), frame.width(),
                       frame.bottom() - rect.bottom()), shade)
            p.fillRect(
                QRectF(frame.left(), rect.top(),
                       rect.left() - frame.left(), rect.height()), shade)
            p.fillRect(
                QRectF(rect.right(), rect.top(),
                       frame.right() - rect.right(), rect.height()), shade)
            thirds = QPen(QColor(255, 255, 255, 70))
            p.setPen(thirds)
            for i in (1, 2):
                x = rect.left() + rect.width() * i / 3
                y = rect.top() + rect.height() * i / 3
                p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
                p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            border = QPen(QColor("white"))
            border.setWidthF(2)
            p.setPen(border)
            p.drawRect(rect)
        if rect is not None and self.crop_tool:
            p.setBrush(QColor("white"))
            for corner in (rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight()):
                p.drawEllipse(corner, 5, 5)
        self._paint_hide_frames(p)
        self._paint_overlays(p, content=True)
        if self.note:
            self._badge(p, self.note, theme.DARK["danger"])
        if self.show_after:
            self._badge(p, tr("Making the picture…"))

    def set_note(self, text: str) -> None:
        """Say `text` in the corner of the picture, with the red dot of a recording."""
        if text != self.note:
            self.note = text
            self.update()

    def _badge(self, p: QPainter, text: str, dot: str = "") -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        metrics = p.fontMetrics()
        room = 14 if dot else 0
        box = QRectF(14, 14, metrics.horizontalAdvance(text) + 16 + room, metrics.height() + 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 160))
        p.drawRoundedRect(box, 6, 6)
        if dot:
            p.setBrush(QColor(dot))
            p.drawEllipse(QPointF(box.left() + 13, box.center().y()), 4, 4)
        p.setPen(QColor("white"))
        p.drawText(box.adjusted(room, 0, 0, 0), Qt.AlignmentFlag.AlignCenter, text)
