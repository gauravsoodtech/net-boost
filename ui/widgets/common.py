"""
ui/widgets/common.py
Small helpers shared by the three screens: labels, cards and the fade-in.
"""
from PyQt5.QtCore import QEasingCurve, QPropertyAnimation
from PyQt5.QtWidgets import QFrame, QGraphicsOpacityEffect, QLabel, QVBoxLayout


def label(text: str = "", name: str = "", wrap: bool = False) -> QLabel:
    """A QLabel. *name* picks a style from dark_theme.qss (titleLabel, dimLabel...)."""
    lbl = QLabel(text)
    if name:
        lbl.setObjectName(name)
    lbl.setWordWrap(wrap)
    return lbl


def card(layout_class=QVBoxLayout) -> QFrame:
    """A rounded panel (QFrame#card in dark_theme.qss). Use card.layout() to fill it."""
    frame = QFrame()
    frame.setObjectName("card")
    box = layout_class(frame)
    box.setContentsMargins(16, 12, 16, 12)
    box.setSpacing(6)
    return frame


def fade_in(widget, ms: int = 220, start: float = 0.0) -> QPropertyAnimation:
    """Fade *widget* in, then drop the effect.

    The effect is removed at the end because Qt draws nested opacity effects
    badly and a leftover effect slows the ping graph down.
    """
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(start)
    widget.setGraphicsEffect(effect)
    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(ms)
    anim.setStartValue(start)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.OutCubic)
    # A newer fade replaces the effect (which stops this one), so only drop our own.
    anim.finished.connect(lambda: widget.graphicsEffect() is effect and widget.setGraphicsEffect(None))
    anim.start(QPropertyAnimation.DeleteWhenStopped)
    return anim
