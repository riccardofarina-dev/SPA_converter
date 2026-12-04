"""SPA Converter - converts OMNIC .SPA spectra to HDF5 or CSV and shows the spectra (Qt interface)."""
import os
import re
import sys

# Qt first, so matplotlib's Qt canvas uses PySide6
from PySide6.QtCore import QItemSelectionModel, QObject, QPointF, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QGroupBox, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QRadioButton,
    QSizePolicy, QStackedWidget, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)
os.environ.setdefault("QT_API", "pyside6")

import matplotlib as mpl
import numpy as np
from matplotlib.backends import backend_pdf  # noqa: F401  imported so the built app includes PDF export
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from matplotlib.ticker import FormatStrFormatter, Locator, MaxNLocator, NullLocator

import spa_core as core

BLUE, GREY, RED = "#0a84ff", "#8a8a8a", "#e5484d"   # blue: a spectrum that can be plotted
YELLOW = "#d4a000"                    # spectrum without lock-in scale in its name (readable on white)
WARNING = "⚠ "
# lock-in scale: the number between "_LIS=1x" (or "_LIS=1.0x") and the next "_" in the file
# name, e.g. sample_LIS=1x50_300K.h5 or sample_LIS=1.0x50_300K.h5 -> 50
# (a number at the very end of the name, sample_LIS=1x50.h5, is accepted too)
LOCKIN_PATTERN = re.compile(r"_LIS=1(?:\.0)?x(\d+(?:\.\d*)?(?:e[-+]?\d+)?)(?=_|$)", re.IGNORECASE)
NO_SCALE_TIP = ("No lock-in scale in the file name (the number between _LIS=1x or _LIS=1.0x and _):\n"
                "the spectrum is plotted without dividing it.")
LEFT_SHARE, RIGHT_SHARE = 2, 3        # left : right width = 40 % : 60 %
PANEL_MARGINS = (10, 8, 10, 8)        # left, top, right, bottom margins of both sides
VIEW_EXTENSIONS = (".h5", ".hdf5", ".csv")       # converted spectra that can be dropped
# data stored in each history entry
SOURCE_ROLE = Qt.ItemDataRole.UserRole           # .h5 / .CSV file to plot (None: no spectrum)
SPA_ROLE = Qt.ItemDataRole.UserRole + 1          # dropped .SPA file waiting for Convert
COLOUR_ROLE = Qt.ItemDataRole.UserRole + 2       # colour of its line while it is plotted
PLACEHOLDER = ("Select files in the history (Ctrl/⌘-click or Shift-click for several), "
               "or drop .h5 / .CSV files anywhere on the window to view them.")

# ----------------------------------------------------------------------------- plot style
PUBLICATION_STYLE = {
    "text.usetex": False,
    "text.latex.preamble": "",
    "font.family": "sans-serif",
    "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
    "axes.labelsize": 10,
    "xtick.labelsize": 8,
    "ytick.labelsize": 8,
    "axes.linewidth": 0.5,
    "lines.linewidth": 1.5,
    "lines.markersize": 5,
    "xtick.major.width": 0.5,
    "ytick.major.width": 0.5,
    "figure.dpi": 300,
    "pdf.fonttype": 42,               # editable text in the PDF
}
# The app draws only this kind of plot, so the style is set for the whole app
# (ticks created later, e.g. while zooming, keep the same look).
mpl.rcParams.update(PUBLICATION_STYLE)

# Okabe-Ito colourblind-friendly colours, one per spectrum (blue first, yellow last)
COLOURS = ["#0072B2", "#D55E00", "#009E73", "#E69F00", "#CC79A7", "#56B4E9", "#000000", "#F0E442"]
FIGSIZE = (3.5, 3.5)                  # inches, also the size of the saved PDF
HC_EV_UM = 1.23984198                 # h*c in eV·µm:  wavelength (µm) = HC_EV_UM / energy (eV)
DEFAULT_LABELS = {
    "wavelength": "Wavelength (µm)",
    "energy": "Energy (eV)",
    "intensity": "PL Intensity (a.u.)",
}


def ev_um(values):
    """Energy (eV) <-> wavelength (µm); the conversion is its own inverse."""
    values = np.asarray(values, dtype=float)
    return np.divide(HC_EV_UM, values, out=np.full_like(values, np.inf), where=values != 0)


def wavelength_ticks(e_min, e_max, min_gap=0.1):
    """Round wavelength values (µm) spread evenly along the energy axis.
    Wavelength ~ 1/energy, so default ticks would crowd at low energy: round values
    (1, 2, 5, 10…) are placed first, then others, only where there is room."""
    tiers = [(1, 2, 5), (3, 4, 6, 8, 1.5, 2.5), (1.2, 7)]
    min_gap *= e_max - e_min                          # as a fraction of the energy range
    chosen = []                                       # energies of the kept ticks
    for tier in tiers:
        for decade in (0.01, 0.1, 1, 10, 100, 1000):
            for mantissa in tier:
                um = mantissa * decade
                energy = HC_EV_UM / um
                if e_min <= energy <= e_max and all(abs(energy - c) >= min_gap for c in chosen):
                    chosen.append(energy)
    return sorted(round(HC_EV_UM / e, 6) for e in chosen)


class WavelengthLocator(Locator):
    """Ticks for the wavelength axis, recomputed for the visible range (zoom, pan)."""

    def __call__(self):
        return self.tick_values(*self.axis.get_view_interval())

    def tick_values(self, vmin, vmax):
        lo, hi = sorted((vmin, vmax))
        if not np.isfinite(hi) or hi <= 0:
            return []
        lo = max(lo, 1e-9)
        ticks = wavelength_ticks(HC_EV_UM / hi, HC_EV_UM / lo)
        if len(ticks) < 3:                            # zoomed in a lot: plain even steps
            ticks = [t for t in MaxNLocator(5).tick_values(lo, hi) if lo <= t <= hi]
        return ticks


def lockin_scale(path):
    """Lock-in scale from the file name (number between _LIS=1x / _LIS=1.0x and _),
    or None if missing."""
    match = LOCKIN_PATTERN.search(os.path.splitext(os.path.basename(path))[0])
    if match is None:
        return None
    scale = float(match.group(1))
    return scale if scale > 0 else None


def download_icon(colour="#333333"):
    """Arrow pointing down into a tray, drawn in code (no icon file needed)."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(colour), 6, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.drawLine(32, 8, 32, 40)                                   # shaft
    painter.drawPolyline([QPointF(18, 27), QPointF(32, 41), QPointF(46, 27)])   # head
    painter.drawPolyline([QPointF(10, 44), QPointF(10, 56), QPointF(54, 56), QPointF(54, 44)])
    painter.end()
    return QIcon(pixmap)


def title_label(text):
    label = QLabel(text)
    font = QFont(label.font())
    font.setPointSize(font.pointSize() + 9)
    font.setBold(True)
    label.setFont(font)
    return label


# ----------------------------------------------------------------------------- widgets
class Worker(QObject):
    """Converts the files in a background thread so the window stays responsive."""
    file_done = Signal(int, int, str, str, str, str)   # index, total, name, result, message, output
    finished = Signal(dict)

    def __init__(self, files, names, fmt, delete):
        super().__init__()
        self.files, self.names, self.fmt, self.delete = files, names, fmt, delete
        self.cancelled = False

    def run(self):
        counts = {core.CREATED: 0, core.EXISTS: 0, core.ERROR: 0}
        for i, path in enumerate(self.files, 1):
            if self.cancelled:
                break
            result, msg = core.convert_file(path, self.fmt, self.delete)
            counts[result] += 1
            output = core.output_path(path, self.fmt) if result != core.ERROR else ""
            self.file_done.emit(i, len(self.files), self.names[i - 1], result, msg, output)
        self.finished.emit(counts)


class SpectrumCanvas(FigureCanvasQTAgg):
    """Interactive plot. Whatever its size on screen, the figure stays 3.5 x 3.5 inches,
    so the plot looks exactly like the saved PDF, only scaled."""

    def __init__(self):
        super().__init__(Figure(figsize=FIGSIZE, layout="constrained"))
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

    def resizeEvent(self, event):
        width = event.size().width()
        if width > 0:
            self.figure._original_dpi = width / FIGSIZE[0]
            self.figure.set_dpi(self.figure._original_dpi * self.device_pixel_ratio)
        super().resizeEvent(event)


class PlotToolbar(NavigationToolbar2QT):
    """matplotlib's toolbar reduced to: reset view, move (pan), zoom to rectangle;
    plus a save-as-PDF button."""
    toolitems = [item for item in NavigationToolbar2QT.toolitems
                 if item[0] in ("Home", "Pan", "Zoom")]

    def __init__(self, canvas, parent, on_save):
        super().__init__(canvas, parent, coordinates=True)
        tips = {"home": "Reset the view",
                "pan": "Move: drag the plot to move the visible region",
                "zoom": "Zoom: draw a rectangle on the plot to zoom into it"}
        for name, tip in tips.items():
            self._actions[name].setToolTip(tip)
        self.addSeparator()
        self.save_action = self.addAction(download_icon(), "Save as PDF", on_save)


class HistoryDelegate(QStyledItemDelegate):
    """A selected entry that is plotted is highlighted with the colour of its line."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        colour = index.data(COLOUR_ROLE)
        if colour and option.state & QStyle.StateFlag.State_Selected:
            colour = QColor(colour)
            brightness = 0.299 * colour.red() + 0.587 * colour.green() + 0.114 * colour.blue()
            option.palette.setColor(QPalette.ColorRole.Highlight, colour)
            option.palette.setColor(QPalette.ColorRole.HighlightedText,
                                    QColor("black" if brightness > 140 else "white"))


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.worker = None
        self.worker_thread = None
        self.running = False
        self.plotted = []              # .h5 / .CSV files of the plotted spectra
        self.last_plottable = None     # newest history entry that has a spectrum
        self.targets = []              # history entry of each file being converted (None: new)
        self.axis_labels = dict(DEFAULT_LABELS)
        self.label_keys = {}           # label text artist -> key in axis_labels
        self.setWindowTitle("SPA Converter")
        self.setMinimumWidth(820)
        self.resize(1000, 700)
        self.setAcceptDrops(True)
        self._build_ui()

    def _build_ui(self):
        outer = QHBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        self.controls = self._build_controls()
        self.visualizer = self._build_visualizer()
        for widget, share in ((self.controls, LEFT_SHARE), (self.visualizer, RIGHT_SHARE)):
            widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            outer.addWidget(widget, share)

    def _build_controls(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(*PANEL_MARGINS)
        layout.setSpacing(12)
        layout.addWidget(title_label("SPA Converter"))
        subtitle = QLabel("OMNIC .SPA spectra → HDF5 or CSV, energy axis in eV")
        subtitle.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        layout.addWidget(subtitle)

        # folder
        folder_box = QGroupBox("Folder")
        folder_row = QHBoxLayout(folder_box)
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText("Choose or drop the folder with the .SPA files")
        self.browse_btn = QPushButton("Browse…")
        self.browse_btn.clicked.connect(self.browse)
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(self.browse_btn)
        layout.addWidget(folder_box)

        # options
        options_box = QGroupBox("Options")
        options = QVBoxLayout(options_box)
        format_row = QHBoxLayout()
        format_row.addWidget(QLabel("Save as"))
        self.h5_radio = QRadioButton(".h5 (HDF5)")
        self.csv_radio = QRadioButton(".CSV")
        self.h5_radio.setChecked(True)
        format_row.addWidget(self.h5_radio)
        format_row.addWidget(self.csv_radio)
        format_row.addStretch(1)
        options.addLayout(format_row)
        self.subfolders_check = QCheckBox("Include subfolders")
        self.delete_check = QCheckBox("Delete the .SPA files after converting")
        self.delete_check.setChecked(True)
        options.addWidget(self.subfolders_check)
        options.addWidget(self.delete_check)
        layout.addWidget(options_box)

        # history of converted and viewed files; selecting one shows its spectrum
        self.history = QListWidget()
        self.history.setAlternatingRowColors(True)
        self.history.setHorizontalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.history.setTextElideMode(Qt.TextElideMode.ElideNone)   # long names scroll sideways
        self.history.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.history.setItemDelegate(HistoryDelegate(self.history))
        self.history.itemSelectionChanged.connect(self.refresh_plot)
        self.history.itemSelectionChanged.connect(self.update_remove_button)
        layout.addWidget(self.history, 1)

        # status + actions
        self.status = QLabel("Choose a folder to start.")
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.remove_btn = QPushButton("−")
        self.remove_btn.setToolTip("Remove the selected entries from the history")
        self.remove_btn.setFixedWidth(self.remove_btn.sizeHint().height() + 8)
        self.remove_btn.setEnabled(False)
        self.remove_btn.clicked.connect(self.remove_selected)
        self.clear_btn = QPushButton("Clear history")
        self.clear_btn.clicked.connect(self.clear_history)
        self.show_btn = QPushButton("Show folder")
        self.show_btn.setEnabled(False)
        self.show_btn.clicked.connect(self.show_folder)
        self.convert_btn = QPushButton("Convert")
        self.convert_btn.setDefault(True)
        self.convert_btn.clicked.connect(self.start)
        buttons = QHBoxLayout()            # status on its own line: the left side is narrower now
        buttons.addWidget(self.remove_btn)         # history buttons on the left
        buttons.addWidget(self.clear_btn)
        buttons.addStretch(1)
        buttons.addWidget(self.convert_btn)
        folder_row.addWidget(self.show_btn)        # next to Browse…
        layout.addWidget(self.status)
        layout.addLayout(buttons)
        return panel

    def _build_visualizer(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(*PANEL_MARGINS)
        layout.setSpacing(12)
        self.visualizer_title = title_label("Spectrum visualizer")
        layout.addWidget(self.visualizer_title)

        self.canvas = SpectrumCanvas()
        self.canvas.mpl_connect("pick_event", self.on_pick)
        self.toolbar = PlotToolbar(self.canvas, panel, self.save_pdf)
        self.toolbar.setEnabled(False)
        layout.addWidget(self.toolbar)

        self.placeholder = QLabel(PLACEHOLDER)
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setWordWrap(True)
        self.plot_stack = QStackedWidget()
        self.plot_stack.addWidget(self.placeholder)
        self.plot_stack.addWidget(self.canvas)
        self.plot_stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout()                       # keeps the square plot centred
        row.addStretch(0)
        row.addWidget(self.plot_stack, 1)
        row.addStretch(0)
        layout.addLayout(row)

        self.normalize_check = QCheckBox("Normalize intensity (0 – 1)")
        self.normalize_check.setToolTip("Scale each spectrum so that its minimum is 0 and its maximum is 1")
        self.normalize_check.toggled.connect(lambda: self.refresh_plot(keep_view=True))
        layout.addWidget(self.normalize_check)
        layout.addStretch(1)
        return panel

    # ----------------------------------------------------------- drag and drop
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        """.SPA files: queued in the history for Convert. .h5 / .CSV files: shown.
        A folder (or any other file): its folder is chosen for converting."""
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        files = [p for p in paths if os.path.isfile(p)]
        spa_files = [p for p in files if extension(p) == ".spa"]
        viewable = [p for p in files if extension(p) in VIEW_EXTENSIONS]
        if spa_files:
            self.queue_spa_files(spa_files)
        if viewable:
            items = [self.add_viewed_file(path) for path in viewable]
            readable = [item for item in items if item.data(SOURCE_ROLE)]
            self.select_entries(readable or items[-1:])     # show all the dropped spectra
        if spa_files or viewable:
            return
        folders = [p if os.path.isdir(p) else os.path.dirname(p) for p in paths]
        if folders and not self.running:
            self.set_folder(folders[0])

    # ------------------------------------------------------------ folder choice
    def browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose folder")
        if folder:
            self.set_folder(folder)

    def set_folder(self, folder):
        self.folder_edit.setText(folder)
        self.folder_edit.setToolTip(folder)       # full path, also when the field is narrow
        self.show_btn.setEnabled(True)
        self.status.setText("Ready. Press Convert.")

    def show_folder(self):
        folder = self.folder_edit.text().strip()
        if os.path.isdir(folder):
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    # ------------------------------------------------------------------ history
    def add_entry(self, text, colour, tooltip, source):
        """Add a line to the history. source is the .h5 / .CSV file to plot, or None."""
        item = QListWidgetItem(text)
        if colour:
            item.setForeground(QColor(colour))
        item.setToolTip(tooltip)
        item.setData(SOURCE_ROLE, source)
        self.history.addItem(item)
        self.history.scrollToBottom()
        return item

    def select_entries(self, items):
        """Select exactly these history entries and plot them (one redraw)."""
        self.history.blockSignals(True)
        self.history.clearSelection()
        for item in items:
            item.setSelected(True)
        if items:
            self.history.setCurrentItem(items[-1], QItemSelectionModel.SelectionFlag.NoUpdate)
        self.history.blockSignals(False)
        self.refresh_plot()
        self.update_remove_button()

    def queued_items(self):
        """Dropped .SPA files waiting for Convert, in history order."""
        items = (self.history.item(row) for row in range(self.history.count()))
        return [item for item in items if item.data(SPA_ROLE)]

    def queue_spa_files(self, paths):
        """Dropped .SPA files: listed in the history (normal text) until Convert is pressed."""
        if self.running:
            self.status.setText("Wait for the conversion to finish, then drop the .SPA files again.")
            return
        queued = {item.data(SPA_ROLE) for item in self.queued_items()}
        for path in map(os.path.abspath, paths):
            if path not in queued:
                item = self.add_entry(os.path.splitext(os.path.basename(path))[0], None, path, None)
                item.setData(SPA_ROLE, path)
                queued.add(path)
        self.status.setText(f"{len(queued)} .SPA file(s) ready. Press Convert.")

    def add_viewed_file(self, path):
        """A dropped .h5 / .CSV file: blue if it can be read, red 'Corrupted' if not."""
        name = os.path.basename(path)
        try:
            core.read_output(path)
        except Exception as exc:
            return self.add_entry(f"Corrupted: {name}", RED, f"{path}\n{exc}", None)
        return self.mark_scale(self.add_entry(os.path.splitext(name)[0], BLUE, path, path))

    def mark_scale(self, item):
        """An entry with a spectrum: yellow with a warning sign if its file name has no
        lock-in scale; otherwise the scale is shown in its tooltip."""
        source = item.data(SOURCE_ROLE)
        scale = lockin_scale(source)
        if scale is None:
            item.setText(WARNING + item.text())
            item.setForeground(QColor(YELLOW))
            item.setToolTip(f"{source}\n{NO_SCALE_TIP}")
        else:
            item.setToolTip(f"{source}\nLock-in scale: {scale:g} (the spectrum is divided by it)")
        return item

    def remove_selected(self):
        """Remove the selected entries from the history (the files are not touched)."""
        rows = sorted((self.history.row(item) for item in self.history.selectedItems()),
                      reverse=True)
        self.history.blockSignals(True)
        for row in rows:
            self.history.takeItem(row)
        self.history.clearSelection()
        self.history.blockSignals(False)
        self.refresh_plot()
        self.update_remove_button()                       # nothing selected now: placeholder
        self.update_remove_button()

    def update_remove_button(self):
        self.remove_btn.setEnabled(not self.running and bool(self.history.selectedItems()))

    def clear_history(self):
        self.history.clear()
        self.last_plottable = None
        self.show_placeholder(PLACEHOLDER)

    # --------------------------------------------------------------- conversion
    def start(self):
        """Convert the .SPA files dropped in the history; if there are none, the folder."""
        queued = self.queued_items()
        if queued:
            files = [item.data(SPA_ROLE) for item in queued]
            names = [item.text() for item in queued]
            self.targets = queued                  # update these entries
        else:
            folder = self.folder_edit.text().strip()
            if not os.path.isdir(folder):
                QMessageBox.warning(self, "SPA Converter",
                                    "Choose a folder, or drop .SPA files on the window, first.")
                return
            files = core.find_spa_files(folder, self.subfolders_check.isChecked())
            if not files:
                QMessageBox.information(self, "SPA Converter", "No .SPA files found in this folder.")
                return
            names = [os.path.splitext(os.path.relpath(p, folder))[0] for p in files]
            self.targets = [None] * len(files)     # new entries

        self.last_plottable = None
        self.set_running(True)
        fmt = "h5" if self.h5_radio.isChecked() else "CSV"
        self.worker = Worker(files, names, fmt, self.delete_check.isChecked())
        self.worker_thread = QThread(self)
        self.worker.moveToThread(self.worker_thread)
        self.worker_thread.started.connect(self.worker.run)
        self.worker.file_done.connect(self.on_file_done)
        self.worker.finished.connect(self.on_finished)
        self.worker.finished.connect(self.worker_thread.quit)
        self.worker_thread.start()

    def on_file_done(self, i, n, name, result, msg, output):
        if result == core.CREATED:
            text, colour, tooltip, source = name, BLUE, output, output
        elif result == core.EXISTS:
            text, colour, tooltip, source = f"{name} (already existed)", GREY, output, output
        else:
            text, colour, tooltip, source = f"{name}  —  {msg}", RED, msg, None
        item = self.targets[i - 1]
        if item is None:
            item = self.add_entry(text, colour, tooltip, source)
        else:                                      # a dropped .SPA file: update its entry
            item.setText(text)
            item.setForeground(QColor(colour))
            item.setToolTip(tooltip)
            item.setData(SOURCE_ROLE, source)
            item.setData(SPA_ROLE, None)
        if source:
            self.mark_scale(item)
            self.last_plottable = item
        self.status.setText(f"Converting… {i} / {n}")

    def on_finished(self, counts):
        self.status.setText(f"Done: {counts[core.CREATED]} converted, "
                            f"{counts[core.EXISTS]} already existed, {counts[core.ERROR]} errors")
        self.set_running(False)
        if self.last_plottable is not None:          # show the newest spectrum
            self.select_entries([self.last_plottable])

    def set_running(self, running):
        self.running = running
        for widget in (self.convert_btn, self.browse_btn, self.folder_edit, self.h5_radio,
                       self.csv_radio, self.subfolders_check, self.delete_check, self.clear_btn):
            widget.setEnabled(not running)
        self.update_remove_button()

    # --------------------------------------------------------------- spectrum
    def refresh_plot(self, keep_view=False):
        """Plot every selected history entry that has a spectrum (in history order).
        keep_view: keep the current energy range (used when switching normalization)."""
        items = sorted(self.history.selectedItems(), key=self.history.row)
        with_spectrum = [item for item in items if item.data(SOURCE_ROLE)]
        if not items:
            self.show_placeholder(PLACEHOLDER)
            return
        if not with_spectrum:
            waiting = any(item.data(SPA_ROLE) for item in items)
            self.show_placeholder("Not converted yet: press Convert." if waiting
                                  else "No spectrum for this entry.")
            return
        spectra, plotted_items, failed = [], [], []
        for item in with_spectrum:
            source = item.data(SOURCE_ROLE)
            try:
                spectra.append((source, *core.read_output(source)))
                plotted_items.append(item)
            except Exception as exc:
                failed.append(f"{os.path.basename(source)}: {exc}")
        if not spectra:
            self.show_placeholder("Could not read:\n" + "\n".join(failed))
            return
        if failed:
            self.status.setText("Could not read " + ", ".join(f.split(":")[0] for f in failed))
        old_xlim = self.canvas.figure.axes[0].get_xlim() if keep_view and self.plotted else None
        self.plot_spectra(spectra, old_xlim)
        self.plotted = [source for source, _, _ in spectra]
        self.set_line_colours({id(item): COLOURS[i % len(COLOURS)] for i, item in enumerate(plotted_items)})

    def set_line_colours(self, colours):
        """Remember each plotted entry's line colour (used for its selection highlight).
        colours: {id(entry): colour}"""
        for row in range(self.history.count()):
            item = self.history.item(row)
            item.setData(COLOUR_ROLE, colours.get(id(item)))
        self.history.viewport().update()

    def show_placeholder(self, text):
        self.plotted = []
        self.set_line_colours({})
        self.placeholder.setText(text)
        self.plot_stack.setCurrentWidget(self.placeholder)
        self.toolbar.setEnabled(False)

    def plot_spectra(self, spectra, xlim=None):
        """Publication-style plot: square, all borders, energy below, wavelength on top.
        spectra: list of (source file, energies, intensities). Several spectra get
        different colours: no legend, their entries in the history are highlighted in the
        same colours. Click an axis label to rename it."""
        fig = self.canvas.figure
        fig.clear()
        ax = fig.add_subplot()
        normalize = self.normalize_check.isChecked()
        for i, (source, energies, spectrum) in enumerate(spectra):
            spectrum = np.asarray(spectrum, dtype=float)
            scale = lockin_scale(source)
            if scale is not None:                           # undo the lock-in amplification
                spectrum = spectrum / scale
            if normalize:                                   # minimum -> 0, maximum -> 1
                low, high = np.nanmin(spectrum), np.nanmax(spectrum)
                spectrum = (spectrum - low) / (high - low) if high > low else spectrum - low
            name = os.path.splitext(os.path.basename(source))[0]
            ax.plot(energies, spectrum, color=COLOURS[i % len(COLOURS)], label=name)
        all_energies = np.concatenate([energies for _, energies, _ in spectra])
        ax.set_xlim(np.nanmin(all_energies), np.nanmax(all_energies))
        ax.set_xlabel(self.axis_labels["energy"])
        ax.set_ylabel(self.axis_labels["intensity"])
        top = ax.secondary_xaxis("top", functions=(ev_um, ev_um))
        top.set_xlabel(self.axis_labels["wavelength"])
        top.xaxis.set_major_locator(WavelengthLocator())
        top.xaxis.set_major_formatter(FormatStrFormatter("%g"))
        top.xaxis.set_minor_locator(NullLocator())
        ax.set_box_aspect(1)
        for spine in ax.spines.values():
            spine.set_visible(True)

        self.label_keys = {ax.xaxis.label: "energy", ax.yaxis.label: "intensity",
                           top.xaxis.label: "wavelength"}
        for text in self.label_keys:
            text.set_picker(True)

        self.plot_stack.setCurrentWidget(self.canvas)
        self.toolbar.setEnabled(True)
        self.toolbar.update()                     # new plot: "reset view" goes back to it
        if xlim is not None:                      # keep the zoomed energy range
            self.toolbar.push_current()           # (the full view stays the "reset" view)
            ax.set_xlim(xlim)
        self.canvas.draw_idle()

    def on_pick(self, event):
        """Click on an axis label: ask for a new text (kept for the next plots too)."""
        key = self.label_keys.get(event.artist)
        if key is None:
            return
        text, ok = QInputDialog.getText(self, "Axis label", "New label:",
                                        text=event.artist.get_text())
        if ok and text.strip():
            self.axis_labels[key] = text.strip()
            event.artist.set_text(text.strip())
            self.canvas.draw_idle()

    def save_pdf(self):
        """One spectrum: PDF next to its file, same name. Several: ask where to save it."""
        if not self.plotted:
            return
        if len(self.plotted) == 1:
            pdf_path = os.path.splitext(self.plotted[0])[0] + ".pdf"
        else:
            suggestion = os.path.join(os.path.dirname(self.plotted[0]), "spectra.pdf")
            pdf_path, _ = QFileDialog.getSaveFileName(self, "Save the plot as PDF", suggestion,
                                                      "PDF (*.pdf)")
            if not pdf_path:                      # cancelled
                return
            if not pdf_path.lower().endswith(".pdf"):
                pdf_path += ".pdf"
        fig = self.canvas.figure
        screen_size = fig.get_size_inches().copy()
        try:
            fig.set_size_inches(FIGSIZE, forward=False)   # the current view, at 3.5 x 3.5 in
            fig.savefig(pdf_path, format="pdf", dpi=300)
        except Exception as exc:
            QMessageBox.warning(self, "SPA Converter", f"Could not save the PDF:\n{exc}")
            return
        finally:
            fig.set_size_inches(screen_size, forward=False)
            self.canvas.draw_idle()
        self.status.setText(f"Saved {os.path.basename(pdf_path)}")

    # ------------------------------------------------------------------ sizing
    def fit_height(self):
        """Left 40 % / right 60 % of the width (set by the layout). The plot is a square
        as wide as the right side, and the window is exactly as tall as needed for it."""
        layout = self.layout()
        if layout is None:                   # window not built yet
            return
        outer = layout.contentsMargins()
        inner = self.visualizer.layout()
        m = inner.contentsMargins()
        width = self.width() - outer.left() - outer.right() - layout.spacing()
        right = width * RIGHT_SHARE / (LEFT_SHARE + RIGHT_SHARE)
        side = int(right - m.left() - m.right())
        chrome = (outer.top() + outer.bottom() + m.top() + m.bottom() + 3 * inner.spacing()
                  + self.visualizer_title.sizeHint().height() + self.toolbar.sizeHint().height()
                  + self.normalize_check.sizeHint().height())
        screen = self.screen()
        if screen is not None:               # never taller than the screen
            side = min(side, screen.availableGeometry().height() - 40 - chrome)
        side = max(side, 250)
        self.plot_stack.setMaximumWidth(side)
        self.plot_stack.setFixedHeight(side)
        controls_height = (self.controls.minimumSizeHint().height()
                           + outer.top() + outer.bottom())
        self.setFixedHeight(max(chrome + side, controls_height))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_height()

    def closeEvent(self, event):
        if self.worker_thread is not None and self.worker_thread.isRunning():
            self.worker.cancelled = True      # finish the file being written, then stop
            self.worker_thread.quit()
            self.worker_thread.wait()
        super().closeEvent(event)


def extension(path):
    return os.path.splitext(path)[1].lower()


def app_file(name):
    """Path of a file shipped with the app (bundled copy in the built app, else next to this script)."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.realpath(__file__)))
    return os.path.join(base, name)


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")           # same look on Windows and macOS, follows dark mode
    app.setWindowIcon(QIcon(app_file("icon.png")))
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
