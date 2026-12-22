"""Read one document or one picture on stdin and write one JPEG on stdout, only in the store's isolated child.
With the kind browser, take the browser screenshot of a page, only in the store's browser sandbox (see browser): the
other arguments are then the program, the width, the height and the byte limit of the PNG.

Arguments: the kind (text/html, text/markdown, or image for a given picture or a screenshot), then the width, the
height and the JPEG quality of the picture (THUMBNAIL_FORM of the store), then the byte limit of the picture
(THUMBNAIL_LIMIT). The documents are the fallback of the browser screenshot.

A given picture (kind image) must be a PNG, JPEG or WebP image. A page gives the largest of the inline data: images
(PNG, JPEG, WebP) of its image elements, at least MIN_SIDE pixels each way, drawn alone. Qt's parsed document names
them, so an image in a comment, a script or a style is not one, and base64 broken over lines is read; a page with none gives its top 800 x 500 document
pixels, scaled to the width. A picture drawn alone fills the width: a tall one shows its top, a wide one sits in the
middle on white. A dense picture can give a larger JPEG than the limit: then the child writes it again with a lower
quality, in the same time limit.

Qt's rich-text engine draws static HTML and Markdown, not a browser page. It runs no script. Do not use the
system resource loader, even for a relative URL. A missing image gets a transparent pixel, not a file lookup.

Exit codes: 0 a JPEG on stdout, 1 no picture, NO_QT no PyQt6 in the child, NOT_A_PICTURE a given picture that Qt
does not decode as PNG, JPEG or WebP within the limits.
"""
import base64
import os
import re
import resource
import subprocess
import sys
import time
import urllib.parse

NO_QT = 3
NOT_A_PICTURE = 4
# Qt's allocation limit in MiB: each image of a page, and the one picture that the child draws alone.
PAGE_IMAGE_LIMIT = 48
ALONE_LIMIT = 128
MIN_SIDE = 64
DATA_IMAGE = re.compile(r'data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/=\t\n\f\r ]+)', re.IGNORECASE)
FORMATS = {'jpeg': b'JPEG', 'png': b'PNG', 'webp': b'WEBP'}


def data_image(name):
    """(bytes, Qt format) of a data: URL of a PNG, JPEG or WebP image, else None. HTML allows ASCII white space
    in base64, as a line break of a long value."""
    match = DATA_IMAGE.fullmatch(name.strip())
    if not match:
        return None
    try:
        data = base64.b64decode(re.sub(r'[\t\n\f\r ]', '', match[2]), validate=True)
    except ValueError:
        return None
    return data, FORMATS[match[1].lower()]


def picture_format(data):
    """The Qt format name of PNG, JPEG or WebP bytes by their signature, else None."""
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return b'PNG'
    if data.startswith(b'\xff\xd8\xff'):
        return b'JPEG'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return b'WEBP'
    return None


# The limits of the browser. The kernel holds each process to BROWSER_DATA bytes of private data and BROWSER_CPU
# seconds, and the sandbox to BROWSER_TASKS processes and threads. BROWSER_MEMORY is no such limit: a check every 50 ms
# adds the private and shared memory of the processes and ends the sandbox above it, so a fast page can go over it for
# a moment. The store looks at the free memory before a start (browser_memory).
BROWSER_DATA = 1024 ** 3
BROWSER_CPU = 20
BROWSER_TASKS = 512
BROWSER_FILE = 128 * 1024 ** 2
BROWSER_MEMORY = 1024 ** 3
SHOT, DOM = '/tmp/shot.png', '/tmp/dom.html'
# The end of a page that left: the empty document (about:blank), or the error page of Chromium for an address that the
# sandbox does not have. Neither one shows the page.
BLANK_PAGE = b'<html><head></head><body></body></html>'
ERROR_PAGE = b'<body class="neterror"'


def memory_field(path, names):
    """The sum in bytes of the named kB lines of a /proc file; 0 for a process that is gone."""
    try:
        with open(path, encoding='ascii', errors='replace') as lines:
            return sum(int(line.split()[1]) * 1024 for line in lines if line.partition(':')[0] in names)
    except (OSError, ValueError, IndexError):
        return 0


def left_page(dom):
    """True when the final document `dom` is empty or an error page of Chromium."""
    return dom.strip() == BLANK_PAGE or ERROR_PAGE in dom


def browser(program, width, height, most):
    """Write a PNG of the first screen of /page.html on stdout, at most `most` bytes and one more. The caller is
    the browser sandbox of the store: no network, no home, no store, and a process namespace of its own. So /proc
    names only the processes of this browser, and the end of this process ends them all. Exit 1: no picture, also for
    a page that left (left_page)."""
    # The task limit counts only this sandbox, because the sandbox has its own user namespace (Linux 5.14).
    for limit, value in ((resource.RLIMIT_DATA, BROWSER_DATA), (resource.RLIMIT_CPU, BROWSER_CPU),
                         (resource.RLIMIT_NPROC, BROWSER_TASKS), (resource.RLIMIT_FSIZE, BROWSER_FILE),
                         (resource.RLIMIT_CORE, 0)):
        resource.setrlimit(limit, (value, value))
    # The other programs of the computer go first, and a lack of memory ends the browser before them.
    os.nice(10)
    with open('/proc/self/oom_score_adj', 'w', encoding='ascii') as handle:
        handle.write('1000')
    # No --no-sandbox: Chromium's own sandbox stays on inside this one. The virtual time runs the timers of the
    # page for 4 seconds of its clock without a wait. WebGL needs the software renderer, because there is no GPU.
    # --dump-dom writes the final document on the standard output of the browser.
    with open(DOM, 'xb') as dom:
        child = subprocess.Popen(
            [program, '--headless=new', '--disable-gpu', '--enable-unsafe-swiftshader', '--hide-scrollbars',
             '--disable-extensions', '--disable-component-update', '--disable-background-networking',
             '--no-first-run', f'--window-size={width},{height}', '--virtual-time-budget=4000',
             f'--screenshot={SHOT}', '--dump-dom', 'file:///page.html'],
            stdin=subprocess.DEVNULL, stdout=dom, stderr=subprocess.DEVNULL)
    while child.poll() is None:
        used = sum(memory_field(f'/proc/{pid}/status', ('RssAnon', 'RssShmem'))
                   for pid in os.listdir('/proc') if pid.isdigit())
        if used > BROWSER_MEMORY:
            return 1
        time.sleep(0.05)
    if child.returncode:
        return 1
    try:
        with open(DOM, 'rb') as handle:
            if left_page(handle.read(1024 ** 2)):
                return 1
        with open(os.open(SHOT, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as handle:
            sys.stdout.buffer.write(handle.read(most + 1))
    except OSError:
        return 1
    return 0


def main():
    if sys.argv[1] == 'browser':
        return browser(sys.argv[2], *(int(value) for value in sys.argv[3:6]))
    # Limit private data allocations, not the address space Qt reserves for libraries and image scaling.
    resource.setrlimit(resource.RLIMIT_DATA, (512 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt, QThreadPool
        from PyQt6.QtGui import QGuiApplication, QImage, QImageReader, QImageWriter, QPainter, QTextDocument
    except ImportError:
        return NO_QT

    def reader(data, fmt):
        """A reader of `data` with only the plugin of `fmt`: no other plugin of the system gets the bytes."""
        buffer = QBuffer()
        buffer.setData(QByteArray(data))
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        found = QImageReader(buffer, fmt)
        found.setAutoDetectImageFormat(False)
        found.buffer = buffer  # The reader does not own the device.
        return found

    def decode(data, fmt):
        QImageReader.setAllocationLimit(ALONE_LIMIT)
        picture = reader(data, fmt).read()
        QImageReader.setAllocationLimit(PAGE_IMAGE_LIMIT)
        return None if picture.isNull() else picture

    def image_names(doc):
        """The sources of the image elements of the parsed document, in page order."""
        names, block = [], doc.begin()
        while block.isValid():
            part = block.begin()
            while not part.atEnd():
                char = part.fragment().charFormat()
                if char.isImageFormat():
                    names.append(char.toImageFormat().name())
                part += 1
            block = block.next()
        return names

    def largest(doc):
        """The decoded largest inline picture of the page by its pixel area, the first one of an equal area, or
        None."""
        found = []
        for place, name in enumerate(image_names(doc)):
            inline = data_image(name)
            if inline is None:
                continue
            data, fmt = inline
            size = reader(data, fmt).size()
            if size.width() >= MIN_SIDE and size.height() >= MIN_SIDE:
                found.append((size.width() * size.height(), place, data, fmt))
        for _, _, data, fmt in sorted(found, key=lambda item: (-item[0], item[1])):
            picture = decode(data, fmt)
            if picture is not None:
                return picture
        return None

    def alone(picture, width, height):
        image = QImage(width, height, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        scale = width / picture.width()
        if picture.height() * scale > height:
            picture = picture.copy(0, 0, picture.width(), max(1, round(height / scale)))
        scaled = picture.scaled(width, min(height, max(1, round(picture.height() * scale))),
                                Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        painter = QPainter(image)
        painter.drawImage(0, (height - scaled.height()) // 2, scaled)
        painter.end()
        return image

    class Document(QTextDocument):
        def loadResource(self, kind, url):
            if kind != self.ResourceType.ImageResource.value:
                return b''
            inline = data_image(urllib.parse.unquote(url.toString())) if url.scheme() == 'data' else None
            if inline:
                picture = QImage.fromData(*inline)
                if not picture.isNull():
                    picture = picture.scaled(760, 475, Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation)
                    self.addResource(kind, url, picture)
                    return picture
            blank = QImage(1, 1, QImage.Format.Format_ARGB32)
            blank.fill(Qt.GlobalColor.transparent)
            return blank

    def parse(kind, source):
        doc = Document()
        doc.setDocumentMargin(12)
        text = source.decode('utf-8', 'replace')
        if kind == 'text/markdown':
            doc.setMarkdown(text)
        else:
            # Qt can treat everything after a headless HTML link as part of that non-visible element.
            doc.setHtml(re.sub(r'<link\b[^<>]*>', '', text, flags=re.IGNORECASE))
        return doc

    def page(doc, width, height):
        if doc.isEmpty():
            return None
        # The layout loads the images of the image elements (loadResource): only for a page that is drawn. A
        # background image loads already in setHtml (parse), also when an inline image wins, in the same limits.
        doc.setTextWidth(800)
        image = QImage(width, height, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        painter.scale(width / 800, height / 500)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        doc.drawContents(painter, QRectF(0, 0, 800, 500))
        painter.end()
        return image

    app = QGuiApplication([])
    QThreadPool.globalInstance().setMaxThreadCount(1)
    QImageReader.setAllocationLimit(PAGE_IMAGE_LIMIT)
    kind = sys.argv[1]
    width, height, quality, limit = (int(value) for value in sys.argv[2:6])
    source = sys.stdin.buffer.read()
    if kind == 'image':
        fmt = picture_format(source)
        picture = decode(source, fmt) if fmt else None
        if picture is None:
            return NOT_A_PICTURE
        image = alone(picture, width, height)
    else:
        doc = parse(kind, source)
        picture = largest(doc)
        image = alone(picture, width, height) if picture is not None else page(doc, width, height)
        if image is None:
            return 1
    # The quality of the form first, then two lower ones for a picture over the limit. No picture when none fits.
    for step in (quality, quality * 3 // 4, quality // 2):
        output = QBuffer()
        output.open(QIODevice.OpenModeFlag.WriteOnly)
        writer = QImageWriter(output, b'JPEG')
        writer.setQuality(step)
        writer.setOptimizedWrite(True)
        # A progressive JPEG of a dense text page is about 9 percent smaller, so fewer pages go over the size limit.
        writer.setProgressiveScanWrite(True)
        if not writer.write(image):
            return 1
        data = bytes(output.data())
        if len(data) <= limit:
            sys.stdout.buffer.write(data)
            return 0
    return 1


if __name__ == '__main__':
    sys.exit(main())
