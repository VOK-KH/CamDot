"""Fusion, with check boxes that stay visible on the dark theme."""
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QProxyStyle, QStyle, QStyleOptionButton, QStyleOptionViewItem

_CHECKS = (
    QStyle.PrimitiveElement.PE_IndicatorCheckBox,
    QStyle.PrimitiveElement.PE_IndicatorItemViewItemCheck,
)
# Fusion outlines a box with the window color darkened, which vanishes on a dark window.
_DARK_OUTLINE_BASE = "#a9bbd4"


class CamDotStyle(QProxyStyle):
    def __init__(self):
        super().__init__("Fusion")

    def drawPrimitive(self, element, option, painter, widget=None):
        if element in _CHECKS and option.palette.color(QPalette.ColorRole.Base).lightness() < 128:
            kind = (QStyleOptionViewItem if isinstance(option, QStyleOptionViewItem)
                    else QStyleOptionButton if isinstance(option, QStyleOptionButton)
                    else type(option))
            option = kind(option)
            palette = QPalette(option.palette)
            palette.setColor(QPalette.ColorRole.Window, QColor(_DARK_OUTLINE_BASE))
            option.palette = palette
        super().drawPrimitive(element, option, painter, widget)
