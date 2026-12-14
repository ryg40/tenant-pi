"""Read one document on stdin and write one JPEG on stdout, only in the store's isolated child.

Qt's rich-text engine draws static HTML and Markdown, not a browser page. It runs no script. Do not use the
system resource loader, even for a relative URL. A missing image gets a transparent pixel, not a file lookup.
"""
import base64
import re
import resource
import sys


def main():
    # Limit private data allocations, not the address space Qt reserves for libraries and image scaling.
    resource.setrlimit(resource.RLIMIT_DATA, (512 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    from PyQt6.QtCore import QBuffer, QIODevice, QRectF, Qt, QThreadPool
    from PyQt6.QtGui import QGuiApplication, QImage, QImageReader, QImageWriter, QPainter, QTextDocument

    class Document(QTextDocument):
        def loadResource(self, kind, url):
            if kind != self.ResourceType.ImageResource.value:
                return b''
            if url.scheme() == 'data':
                header, _, payload = bytes(url.toEncoded()).partition(b',')
                formats = {b'data:image/jpeg;base64': b'JPEG', b'data:image/png;base64': b'PNG',
                           b'data:image/webp;base64': b'WEBP'}
                fmt = formats.get(header.lower())
                if fmt:
                    try:
                        picture = QImage.fromData(base64.b64decode(payload, validate=True), fmt)
                        if not picture.isNull():
                            picture = picture.scaled(760, 475, Qt.AspectRatioMode.KeepAspectRatio,
                                                     Qt.TransformationMode.SmoothTransformation)
                            self.addResource(kind, url, picture)
                            return picture
                    except ValueError:
                        pass
            blank = QImage(1, 1, QImage.Format.Format_ARGB32)
            blank.fill(Qt.GlobalColor.transparent)
            return blank

    app = QGuiApplication([])
    QThreadPool.globalInstance().setMaxThreadCount(1)
    QImageReader.setAllocationLimit(48)
    doc = Document()
    doc.setDocumentMargin(12)
    source = sys.stdin.buffer.read().decode('utf-8', 'replace')
    if sys.argv[1] == 'text/markdown':
        doc.setMarkdown(source)
    else:
        # Qt can treat everything after a headless HTML link as part of that non-visible element.
        doc.setHtml(re.sub(r'<link\b[^<>]*>', '', source, flags=re.IGNORECASE))
    doc.setTextWidth(800)
    if doc.isEmpty():
        return 1
    image = QImage(256, 160, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    painter.scale(0.32, 0.32)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    doc.drawContents(painter, QRectF(0, 0, 800, 500))
    painter.end()
    output = QBuffer()
    output.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QImageWriter(output, b'JPEG')
    writer.setQuality(50)
    writer.setOptimizedWrite(True)
    if not writer.write(image):
        return 1
    sys.stdout.buffer.write(bytes(output.data()))
    return 0


if __name__ == '__main__':
    sys.exit(main())
