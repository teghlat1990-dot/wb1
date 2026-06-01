from .base import DrawingObject
from PyQt5.QtCore import QRectF, QPointF
from PyQt5.QtGui import QPainterPath

class LineObject(DrawingObject):
    def __init__(self, start, end):
        super().__init__()
        self.start = start
        self.end = end
        self.path = QPainterPath()
        self.update_path()
    
    def update_path(self):
        self.path = QPainterPath()
        self.path.moveTo(self.start)
        self.path.lineTo(self.end)
    
    def boundingRect(self):
        return self.path.boundingRect().adjusted(-5, -5, 5, 5)
    
    def paint(self, painter, option, widget):
        painter.setPen(self.pen)
        painter.drawPath(self.path)
