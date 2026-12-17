"""wxPython user interface (docs/SPEC.md, section 9).

wxPython comes from the KiCad Python interpreter (GEN-7). Only this module
and app.py import wx.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, List, Optional, Tuple

import wx

from . import __version__
from .analysis import Result
from .colormap import SCALE_LABELS, SCALES, color
from .grid import Cancelled
from .model import (CLIP_MAX_PCT, GRID_MAX_MM, GRID_MIN_MM, GRID_STEP_MM, MODES, ORIGINS, SCALE_NAMES,
                    THT_ACTIONS, Settings)
from .render import filters_text, heatmap_rgba, legend_labels, percent, scale_text, view_name

TITLE = "boardsurvey"
MODE_LABELS = {"absolute": "Absolute (0 % to 100 %)", "normalized": "Normalized (lowest to highest)",
               "manual": "Manual range"}
THT_LABELS = {"copper": "Count as copper", "obstacle": "Obstacles", "ignore": "Ignore (empty board)"}
ORIGIN_LABELS = {"board": "Board corner", "grid": "KiCad grid origin"}
PREVIEW_MAX_PX = 2000


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def run_with_progress(parent: Optional[wx.Window], title: str,
                      work: Callable[[Callable[[float, str], None], Callable[[], bool]], object]):
    """Run work(progress, cancel) in a thread and show a progress dialog.

    The user interface does not freeze, and the user can stop the work (PRF-3,
    section 9.2). Raises Cancelled if the user stops it, or the error of the work.
    """
    state = {"fraction": 0.0, "text": "Starting", "done": False, "value": None, "error": None}
    stop = threading.Event()

    def progress(fraction: float, text: str) -> None:
        state["fraction"], state["text"] = fraction, text

    def target() -> None:
        try:
            state["value"] = work(progress, stop.is_set)
        except BaseException as exc:  # Give the error to the main thread.
            state["error"] = exc
        finally:
            state["done"] = True

    dialog = wx.ProgressDialog(title, "Starting" + " " * 60, maximum=1000, parent=parent,
                               style=wx.PD_APP_MODAL | wx.PD_CAN_ABORT | wx.PD_ELAPSED_TIME
                               | wx.PD_AUTO_HIDE)
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    try:
        while not state["done"]:
            value = min(999, int(state["fraction"] * 1000))
            keep_going, _ = dialog.Update(value, state["text"])
            if not keep_going and not stop.is_set():
                stop.set()
                dialog.Update(value, "Stopping")
            time.sleep(0.05)
    finally:
        dialog.Destroy()
    if state["error"] is not None:
        raise state["error"]
    if stop.is_set():
        raise Cancelled()
    return state["value"]


def show_error(parent: Optional[wx.Window], text: str) -> None:
    wx.MessageBox(text, TITLE, wx.OK | wx.ICON_ERROR, parent)


def pil_to_wx(image) -> wx.Image:
    rgba = image.convert("RGBA")
    result = wx.Image(rgba.width, rgba.height)
    result.SetData(rgba.convert("RGB").tobytes())
    result.SetAlpha(rgba.getchannel("A").tobytes())
    return result


# ---------------------------------------------------------------------------
# Settings dialog (section 9.2)
# ---------------------------------------------------------------------------


class SettingsDialog(wx.Dialog):
    """The settings of docs/SPEC.md, section 5, in two columns."""

    def __init__(self, parent: Optional[wx.Window], board_name: str, layers: List[str],
                 overlay_layers: List[str], settings: Settings,
                 get_selection: Optional[Callable[[], List[str]]] = None):
        super().__init__(parent, title=f"{TITLE}: {board_name}",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.layer_names = layers
        self.overlay_names = overlay_layers or [settings.overlay_layer]
        self.get_selection = get_selection

        columns = wx.BoxSizer(wx.HORIZONTAL)
        columns.Add(self._analysis_box(settings), 1, wx.EXPAND | wx.RIGHT, 12)
        right = wx.BoxSizer(wx.VERTICAL)
        right.Add(self._scale_box(settings), 0, wx.EXPAND | wx.BOTTOM, 12)
        right.Add(self._obstacle_box(settings), 1, wx.EXPAND)
        columns.Add(right, 1, wx.EXPAND)

        main = wx.BoxSizer(wx.VERTICAL)
        main.Add(columns, 1, wx.EXPAND | wx.ALL, 12)

        # ERR-4: problems show here.
        self.problem = wx.StaticText(self, label="")
        self.problem.SetForegroundColour(wx.Colour(200, 0, 0))
        main.Add(self.problem, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 12)

        button_row = wx.StdDialogButtonSizer()
        self.analyze = wx.Button(self, wx.ID_OK, label="Analyze")
        self.analyze.SetDefault()
        button_row.AddButton(self.analyze)
        button_row.AddButton(wx.Button(self, wx.ID_CANCEL, label="Cancel"))
        button_row.Realize()
        main.Add(button_row, 0, wx.EXPAND | wx.ALL, 12)

        self.analyze.Bind(wx.EVT_BUTTON, self._on_analyze)
        self._update_mode()
        self.SetSizerAndFit(main)
        self.SetMinSize(self.GetSize())
        self.CentreOnScreen()

    # Layout
    def _analysis_box(self, settings: Settings) -> wx.Sizer:
        box = wx.StaticBoxSizer(wx.VERTICAL, self, "Analysis")
        parent = box.GetStaticBox()
        form = wx.FlexGridSizer(cols=2, vgap=8, hgap=10)
        form.AddGrowableCol(1)

        # IN-2: copper layers
        self.layers = wx.CheckListBox(parent, choices=self.layer_names,
                                      size=(-1, min(220, 26 * len(self.layer_names) + 10)))
        selected = set(self.layer_names if settings.layers is None else settings.layers)
        for i, name in enumerate(self.layer_names):
            self.layers.Check(i, name in selected)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        all_button = wx.Button(parent, label="All")
        none_button = wx.Button(parent, label="None")
        all_button.Bind(wx.EVT_BUTTON, lambda e: self._check_all(True))
        none_button.Bind(wx.EVT_BUTTON, lambda e: self._check_all(False))
        buttons.Add(all_button, 0, wx.RIGHT, 6)
        buttons.Add(none_button)
        layer_box = wx.BoxSizer(wx.VERTICAL)
        layer_box.Add(self.layers, 1, wx.EXPAND)
        layer_box.Add(buttons, 0, wx.TOP, 4)
        form.Add(wx.StaticText(parent, label="Copper layers:"), 0, wx.ALIGN_TOP | wx.TOP, 4)
        form.Add(layer_box, 1, wx.EXPAND)

        # IN-3: grid size
        self.grid = wx.SpinCtrlDouble(parent, min=GRID_MIN_MM, max=GRID_MAX_MM,
                                      initial=settings.grid_mm, inc=GRID_STEP_MM)
        self.grid.SetDigits(2)
        form.Add(wx.StaticText(parent, label="Grid size:"), 0, wx.ALIGN_CENTER_VERTICAL)
        form.Add(_with_unit(parent, self.grid, "mm"))

        # IN-7: grid origin
        self.origin = wx.Choice(parent, choices=[ORIGIN_LABELS[o] for o in ORIGINS])
        self.origin.SetSelection(ORIGINS.index(settings.origin))
        form.Add(wx.StaticText(parent, label="Grid origin:"), 0, wx.ALIGN_CENTER_VERTICAL)
        form.Add(self.origin, 0, wx.EXPAND)

        # IN-6, IN-8
        self.include_zones = wx.CheckBox(parent, label="Include zone fills (planes)")
        self.include_zones.SetValue(settings.include_zones)
        self.hide_partial = wx.CheckBox(parent, label="Hide partial cells")
        self.hide_partial.SetToolTip("Partial cells have less than 25 % available area: "
                                     "at the board edge, or mostly obstacles.")
        self.hide_partial.SetValue(settings.hide_partial)
        form.Add(wx.StaticText(parent, label=""))
        form.Add(self.include_zones)
        form.Add(wx.StaticText(parent, label=""))
        form.Add(self.hide_partial)

        # IN-9: overlay layer
        self.overlay = wx.Choice(parent, choices=self.overlay_names)
        if settings.overlay_layer in self.overlay_names:
            self.overlay.SetSelection(self.overlay_names.index(settings.overlay_layer))
        else:
            self.overlay.SetSelection(0)
        form.Add(wx.StaticText(parent, label="Overlay layer:"), 0, wx.ALIGN_CENTER_VERTICAL)
        form.Add(self.overlay, 0, wx.EXPAND)

        box.Add(form, 1, wx.EXPAND | wx.ALL, 8)
        return box

    def _scale_box(self, settings: Settings) -> wx.Sizer:
        box = wx.StaticBoxSizer(wx.VERTICAL, self, "Color scale")
        parent = box.GetStaticBox()
        form = wx.FlexGridSizer(cols=2, vgap=8, hgap=10)
        form.AddGrowableCol(1)

        # IN-4: color scale
        self.scale = wx.Choice(parent, choices=[SCALE_LABELS[s] for s in SCALE_NAMES])
        self.scale.SetSelection(SCALE_NAMES.index(settings.scale))
        form.Add(wx.StaticText(parent, label="Colors:"), 0, wx.ALIGN_CENTER_VERTICAL)
        form.Add(self.scale, 0, wx.EXPAND)

        # IN-5, IN-16, IN-17: scale mode and range (section 7.1)
        self.mode = wx.RadioBox(parent, label="Scale mode", choices=[MODE_LABELS[m] for m in MODES],
                                majorDimension=1, style=wx.RA_SPECIFY_COLS)
        self.mode.SetSelection(MODES.index(settings.mode))
        self.mode.Bind(wx.EVT_RADIOBOX, lambda e: self._update_mode())
        form.Add(wx.StaticText(parent, label=""))
        form.Add(self.mode, 0, wx.EXPAND)

        self.clip = wx.SpinCtrlDouble(parent, min=0.0, max=CLIP_MAX_PCT, initial=settings.clip_pct,
                                      inc=0.5)
        self.clip.SetDigits(1)
        self.clip.SetToolTip("Normalized mode: the scale ignores this percent of the cells at "
                             "each end. These cells get the color at the end of the scale.")
        form.Add(wx.StaticText(parent, label="Ignore outliers:"), 0, wx.ALIGN_CENTER_VERTICAL)
        form.Add(_with_unit(parent, self.clip, "% of cells at each end"))

        self.range_min = wx.SpinCtrlDouble(parent, min=0.0, max=100.0,
                                           initial=settings.range_min_pct, inc=5.0)
        self.range_max = wx.SpinCtrlDouble(parent, min=0.0, max=100.0,
                                           initial=settings.range_max_pct, inc=5.0)
        for control in (self.range_min, self.range_max):
            control.SetDigits(1)
        manual = wx.BoxSizer(wx.HORIZONTAL)
        manual.Add(self.range_min, 0, wx.ALIGN_CENTER_VERTICAL)
        manual.Add(wx.StaticText(parent, label="% to"), 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT | wx.RIGHT, 6)
        manual.Add(_with_unit(parent, self.range_max, "%"), 0, wx.ALIGN_CENTER_VERTICAL)
        form.Add(wx.StaticText(parent, label="Manual range:"), 0, wx.ALIGN_CENTER_VERTICAL)
        form.Add(manual)

        box.Add(form, 1, wx.EXPAND | wx.ALL, 8)
        return box

    def _obstacle_box(self, settings: Settings) -> wx.Sizer:
        box = wx.StaticBoxSizer(wx.VERTICAL, self, "Obstacles (not routing space)")
        parent = box.GetStaticBox()
        form = wx.FlexGridSizer(cols=2, vgap=8, hgap=10)
        form.AddGrowableCol(1)

        # IN-13, IN-14: obstacle footprints (FIL-2, FIL-3)
        self.exclude = wx.TextCtrl(parent, value=settings.exclude_refs)
        self.exclude.SetToolTip("References or patterns, separated by commas. "
                                "* matches all characters. Example: H*, J5")
        self.use_selection = wx.Button(parent, label="Use selection")
        self.use_selection.SetToolTip("Add the footprints that are selected in the PCB Editor.")
        self.use_selection.Bind(wx.EVT_BUTTON, self._on_use_selection)
        self.use_selection.Enable(self.get_selection is not None)
        refs = wx.BoxSizer(wx.HORIZONTAL)
        refs.Add(self.exclude, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        refs.Add(self.use_selection, 0, wx.ALIGN_CENTER_VERTICAL)
        form.Add(wx.StaticText(parent, label="Footprints:"), 0, wx.ALIGN_CENTER_VERTICAL)
        form.Add(refs, 1, wx.EXPAND)

        self.not_in_schematic = wx.CheckBox(parent, label="Footprints that are not in the schematic")
        self.not_in_schematic.SetValue(settings.exclude_not_in_schematic)
        self.not_in_bom = wx.CheckBox(parent, label="Footprints that are excluded from the BOM")
        self.not_in_bom.SetValue(settings.exclude_not_in_bom)
        self.dnp = wx.CheckBox(parent, label="Do-not-populate footprints")
        self.dnp.SetValue(settings.exclude_dnp)
        attributes = wx.BoxSizer(wx.VERTICAL)
        for control in (self.not_in_schematic, self.not_in_bom, self.dnp):
            attributes.Add(control, 0, wx.BOTTOM, 4)
        form.Add(wx.StaticText(parent, label="Also:"), 0, wx.ALIGN_TOP | wx.TOP, 2)
        form.Add(attributes)

        # IN-15: through-hole pads (FIL-5)
        self.tht = wx.Choice(parent, choices=[THT_LABELS[a] for a in THT_ACTIONS])
        self.tht.SetSelection(THT_ACTIONS.index(settings.tht_pads))
        form.Add(wx.StaticText(parent, label="Through-hole pads:"), 0, wx.ALIGN_CENTER_VERTICAL)
        form.Add(self.tht, 0, wx.EXPAND)

        box.Add(form, 1, wx.EXPAND | wx.ALL, 8)
        return box

    # Values
    def _check_all(self, value: bool) -> None:
        for i in range(self.layers.GetCount()):
            self.layers.Check(i, value)

    def _update_mode(self) -> None:
        mode = MODES[self.mode.GetSelection()]
        self.clip.Enable(mode == "normalized")
        self.range_min.Enable(mode == "manual")
        self.range_max.Enable(mode == "manual")

    def settings(self) -> Settings:
        checked = [self.layer_names[i] for i in range(self.layers.GetCount()) if self.layers.IsChecked(i)]
        return Settings(
            layers=None if len(checked) == len(self.layer_names) else checked,
            grid_mm=round(self.grid.GetValue(), 4),
            scale=SCALE_NAMES[self.scale.GetSelection()],
            mode=MODES[self.mode.GetSelection()],
            include_zones=self.include_zones.GetValue(),
            origin=ORIGINS[self.origin.GetSelection()],
            hide_partial=self.hide_partial.GetValue(),
            overlay_layer=self.overlay_names[self.overlay.GetSelection()],
            exclude_refs=self.exclude.GetValue().strip(),
            exclude_not_in_schematic=self.not_in_schematic.GetValue(),
            exclude_not_in_bom=self.not_in_bom.GetValue(),
            exclude_dnp=self.dnp.GetValue(),
            tht_pads=THT_ACTIONS[self.tht.GetSelection()],
            clip_pct=round(self.clip.GetValue(), 2),
            range_min_pct=round(self.range_min.GetValue(), 2),
            range_max_pct=round(self.range_max.GetValue(), 2),
        )

    def _show_problem(self, text: str) -> None:
        self.problem.SetLabel(text)
        self.Layout()
        self.Fit()

    def _on_use_selection(self, event: Optional[wx.CommandEvent]) -> None:
        """FIL-3: add the references of the selected footprints to the list."""
        try:
            references = self.get_selection() if self.get_selection else []
        except Exception as exc:
            self._show_problem(f"Cannot read the selection from KiCad: {exc}")
            return
        if not references:
            self._show_problem("Select one or more footprints in the PCB Editor, "
                               "then click Use selection.")
            return
        current = [part.strip() for part in self.exclude.GetValue().split(",") if part.strip()]
        known = {part.upper() for part in current}
        added = [ref for ref in references if ref.upper() not in known]
        self.exclude.SetValue(", ".join(current + added))
        self._show_problem("")

    def _on_analyze(self, event: wx.CommandEvent) -> None:
        settings = self.settings()
        problems = settings.validate()
        if settings.layers is not None and not settings.layers:
            problems = problems or ["Select one or more copper layers."]
        if problems:
            self._show_problem("\n".join(problems))
            return
        self.EndModal(wx.ID_OK)


def _with_unit(parent: wx.Window, control: wx.Window, unit: str) -> wx.Sizer:
    row = wx.BoxSizer(wx.HORIZONTAL)
    row.Add(control, 0, wx.ALIGN_CENTER_VERTICAL)
    row.Add(wx.StaticText(parent, label=unit), 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 6)
    return row


# ---------------------------------------------------------------------------
# Result window (section 9.3)
# ---------------------------------------------------------------------------


class HeatmapPanel(wx.Panel):
    """Shows the heatmap and the board outline. Reports the cell under the pointer."""

    def __init__(self, parent: wx.Window, on_hover: Callable[[Optional[Tuple[int, int]]], None]):
        super().__init__(parent, style=wx.BORDER_SUNKEN)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetMinSize((480, 360))
        self.on_hover = on_hover
        self.result: Optional[Result] = None
        self.index: Optional[int] = None
        self.base: Optional[wx.Image] = None
        self.bitmap: Optional[wx.Bitmap] = None
        self.hover: Optional[Tuple[int, int]] = None
        self.transform = (0.0, 0.0, 1.0)  # (left px, top px, px per mm)
        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_SIZE, self._on_size)
        self.Bind(wx.EVT_MOTION, self._on_motion)
        self.Bind(wx.EVT_LEAVE_WINDOW, self._on_leave)

    def show(self, result: Result, index: Optional[int]) -> None:
        self.result, self.index = result, index
        grid = result.grid
        pixels_per_cell = max(1, min(8, PREVIEW_MAX_PX // max(grid.cols, grid.rows)))
        self.base = pil_to_wx(heatmap_rgba(result, index, pixels_per_cell))
        self.bitmap = None
        self.Refresh()

    def _layout(self) -> None:
        if self.result is None or self.base is None:
            return
        grid = self.result.grid
        width, height = self.GetClientSize()
        margin = 10
        width_mm, height_mm = grid.cols * grid.size, grid.rows * grid.size
        scale = max(0.01, min((width - 2 * margin) / width_mm, (height - 2 * margin) / height_mm))
        w, h = max(1, int(width_mm * scale)), max(1, int(height_mm * scale))
        left, top = (width - w) / 2.0, (height - h) / 2.0
        self.transform = (left, top, scale)
        self.bitmap = wx.Bitmap(self.base.Scale(w, h, wx.IMAGE_QUALITY_NORMAL))

    def _on_size(self, event: wx.SizeEvent) -> None:
        self.bitmap = None
        self.Refresh()
        event.Skip()

    def _to_px(self, x: float, y: float) -> Tuple[float, float]:
        left, top, scale = self.transform
        grid = self.result.grid
        return left + (x - grid.x0) * scale, top + (y - grid.y0) * scale

    def _on_paint(self, event: wx.PaintEvent) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(wx.Colour(255, 255, 255)))
        dc.Clear()
        if self.result is None:
            return
        if self.bitmap is None:
            self._layout()
        left, top, scale = self.transform
        dc.DrawBitmap(self.bitmap, int(left), int(top), True)

        import shapely  # Only for the outline rings

        outlines = [(self.result.region, wx.Pen(wx.Colour(40, 40, 40), 2))]
        if self.result.obstacles is not None:  # FIL-4
            outlines.append((self.result.obstacles, wx.Pen(wx.Colour(120, 120, 120), 1)))
        for geometry, pen in outlines:
            dc.SetPen(pen)
            for part in shapely.get_parts(geometry):
                if part.geom_type != "Polygon":
                    continue
                for ring in [part.exterior] + list(part.interiors):
                    points = [wx.Point(*map(int, self._to_px(x, y))) for x, y in ring.coords]
                    dc.DrawLines(points)

        if self.hover is not None:
            x0, y0, x1, y1 = self.result.grid.cell_bounds(*self.hover)
            (px0, py0), (px1, py1) = self._to_px(x0, y0), self._to_px(x1, y1)
            dc.SetPen(wx.Pen(wx.Colour(0, 0, 0), 2))
            dc.SetBrush(wx.TRANSPARENT_BRUSH)
            dc.DrawRectangle(int(px0), int(py0), max(2, int(px1 - px0)), max(2, int(py1 - py0)))

    def _on_motion(self, event: wx.MouseEvent) -> None:
        if self.result is None:
            return
        left, top, scale = self.transform
        grid = self.result.grid
        x = grid.x0 + (event.GetX() - left) / scale
        y = grid.y0 + (event.GetY() - top) / scale
        cell = grid.cell_at(x, y)
        if cell is not None and not self.result.in_result[cell]:
            cell = None
        if cell != self.hover:
            self.hover = cell
            self.Refresh()
            self.on_hover(cell)

    def _on_leave(self, event: wx.MouseEvent) -> None:
        if self.hover is not None:
            self.hover = None
            self.Refresh()
            self.on_hover(None)


class LegendPanel(wx.Panel):
    def __init__(self, parent: wx.Window):
        super().__init__(parent, size=(130, 240))
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.result: Optional[Result] = None
        self.index: Optional[int] = None
        self.Bind(wx.EVT_PAINT, self._on_paint)

    def show(self, result: Result, index: Optional[int]) -> None:
        self.result, self.index = result, index
        self.Refresh()

    def _on_paint(self, event: wx.PaintEvent) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(self.GetBackgroundColour()))
        dc.Clear()
        if self.result is None:
            return
        top, height, left, width = 10, 200, 10, 22
        scale = self.result.settings.scale
        for i in range(height):
            r, g, b = color(1.0 - i / (height - 1), scale)
            dc.SetPen(wx.Pen(wx.Colour(r, g, b)))
            dc.DrawLine(left, top + i, left + width, top + i)
        dc.SetPen(wx.Pen(wx.Colour(40, 40, 40)))
        dc.SetBrush(wx.TRANSPARENT_BRUSH)
        dc.DrawRectangle(left, top, width, height)
        low, middle, high = legend_labels(self.result, self.index)
        dc.SetTextForeground(self.GetForegroundColour())
        for label, y in ((high, top), (middle, top + height // 2), (low, top + height)):
            dc.DrawText(label, left + width + 6, y - 8)


class ResultFrame(wx.Frame):
    def __init__(self, controller, result: Result):
        super().__init__(None, title=f"{TITLE}: {result.snapshot_name}", size=(1100, 760))
        self.controller = controller
        self.result = result
        self.index: Optional[int] = None

        panel = wx.Panel(self)
        main = wx.BoxSizer(wx.VERTICAL)

        top = wx.BoxSizer(wx.HORIZONTAL)
        top.Add(wx.StaticText(panel, label="View:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.view = wx.Choice(panel)
        self.view.Bind(wx.EVT_CHOICE, self._on_view)
        top.Add(self.view, 0, wx.RIGHT, 12)
        self.summary = wx.StaticText(panel, label="")
        top.Add(self.summary, 1, wx.ALIGN_CENTER_VERTICAL)
        main.Add(top, 0, wx.EXPAND | wx.ALL, 8)

        middle = wx.BoxSizer(wx.HORIZONTAL)
        self.heatmap = HeatmapPanel(panel, self._on_hover)
        middle.Add(self.heatmap, 1, wx.EXPAND | wx.RIGHT, 8)
        side = wx.BoxSizer(wx.VERTICAL)
        self.legend = LegendPanel(panel)
        side.Add(self.legend, 0, wx.BOTTOM, 8)
        self.stats = wx.StaticText(panel, label="")
        side.Add(self.stats, 0)
        middle.Add(side, 0, wx.EXPAND)
        main.Add(middle, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        self.warnings = wx.StaticText(panel, label="")
        self.warnings.SetForegroundColour(wx.Colour(160, 80, 0))
        main.Add(self.warnings, 0, wx.EXPAND | wx.ALL, 8)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        for label, handler in (("Export PNG...", self._on_png), ("Export CSV...", self._on_csv),
                               ("Place overlay", self._on_place), ("Remove overlay", self._on_remove),
                               ("Settings...", self._on_settings)):
            button = wx.Button(panel, label=label)
            button.Bind(wx.EVT_BUTTON, handler)
            buttons.Add(button, 0, wx.RIGHT, 6)
        buttons.AddStretchSpacer()
        close = wx.Button(panel, wx.ID_CLOSE, label="Close")
        close.Bind(wx.EVT_BUTTON, lambda e: self.Close())
        buttons.Add(close)
        main.Add(buttons, 0, wx.EXPAND | wx.ALL, 8)

        panel.SetSizer(main)
        self.status = self.CreateStatusBar()
        self.show_result(result)
        self.CentreOnScreen()

    # Content
    def show_result(self, result: Result) -> None:
        self.result = result
        choices = [view_name(result, None)] + [layer.name for layer in result.layers]
        old = self.view.GetStringSelection()
        self.view.SetItems(choices)
        self.view.SetSelection(choices.index(old) if old in choices else 0)
        self.index = None if self.view.GetSelection() == 0 else self.view.GetSelection() - 1
        self.SetTitle(f"{TITLE}: {result.snapshot_name}")
        s = result.settings
        self.summary.SetLabel(
            f"Layers: {', '.join(layer.name for layer in result.layers)}  |  "
            f"Grid {s.grid_mm:g} mm, {result.grid.cols} x {result.grid.rows} cells  |  "
            f"{scale_text(s)}  |  zones {'included' if s.include_zones else 'excluded'}  |  "
            f"{result.seconds:.1f} s\n{filters_text(result)}")
        self.warnings.SetLabel("\n".join(result.warnings))
        self._refresh_view()

    def _refresh_view(self) -> None:
        self.heatmap.show(self.result, self.index)
        self.legend.show(self.result, self.index)
        st = self.result.statistics(self.index)
        lines = [view_name(self.result, self.index), "",
                 f"Cells: {st.cells}", f"Minimum: {percent(st.minimum)}",
                 f"Maximum: {percent(st.maximum)}", f"Mean of cells: {percent(st.mean)}",
                 f"Overall: {percent(st.overall)}", "", "Highest cells:"]
        grid = self.result.grid
        for row, col, value in st.top:
            x0, y0, _, _ = grid.cell_bounds(row, col)
            lines.append(f"  {percent(value)} at x {x0:.2f}, y {y0:.2f} mm")
        self.stats.SetLabel("\n".join(lines))
        self.Layout()
        self.GetChildren()[0].Layout()

    # Events
    def _on_view(self, event: wx.CommandEvent) -> None:
        selection = self.view.GetSelection()
        self.index = None if selection <= 0 else selection - 1
        self._refresh_view()

    def _on_hover(self, cell: Optional[Tuple[int, int]]) -> None:
        if cell is None:
            self.status.SetStatusText("")
            return
        info = self.result.cell(*cell)
        if info is None:
            self.status.SetStatusText("")
            return
        x0, y0, x1, y1 = info.bounds
        layers = "  ".join(f"{name} {percent(value)}" for name, value in info.layers)
        partial = "  (partial cell)" if info.partial else ""
        self.status.SetStatusText(
            f"x {x0:.2f} to {x1:.2f} mm, y {y0:.2f} to {y1:.2f} mm  |  "
            f"All selected layers {percent(info.utilization)}  |  {layers}{partial}")

    def _on_png(self, event: wx.CommandEvent) -> None:
        self.controller.export("png", self, self.index)

    def _on_csv(self, event: wx.CommandEvent) -> None:
        self.controller.export("csv", self, self.index)

    def _on_place(self, event: wx.CommandEvent) -> None:
        self.controller.place_overlay(self, self.index)

    def _on_remove(self, event: wx.CommandEvent) -> None:
        self.controller.remove_overlay(self)

    def _on_settings(self, event: wx.CommandEvent) -> None:
        self.controller.ask_settings(self)


def ask_unfilled(parent: Optional[wx.Window], names: List[str]) -> str:
    """ERR-6: return "refill", "continue", or "stop"."""
    listed = "\n".join(f"  {name}" for name in names[:10])
    more = f"\n  and {len(names) - 10} more" if len(names) > 10 else ""
    dialog = wx.MessageDialog(
        parent,
        "These copper zones on the selected layers are not filled:\n\n"
        f"{listed}{more}\n\nUnfilled zones have no copper in the analysis. "
        "Refill all zones of the board first?",
        TITLE, wx.YES_NO | wx.CANCEL | wx.ICON_WARNING)
    dialog.SetYesNoCancelLabels("Refill zones", "Continue", "Stop")
    answer = dialog.ShowModal()
    dialog.Destroy()
    return {wx.ID_YES: "refill", wx.ID_NO: "continue"}.get(answer, "stop")


def save_dialog(parent: wx.Window, kind: str, default_path) -> Optional[str]:
    wildcard = {"png": "PNG image (*.png)|*.png", "csv": "CSV file (*.csv)|*.csv"}[kind]
    dialog = wx.FileDialog(parent, f"Export {kind.upper()}", defaultDir=str(default_path.parent),
                           defaultFile=default_path.name, wildcard=wildcard,
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT)
    try:
        if dialog.ShowModal() != wx.ID_OK:
            return None
        return dialog.GetPath()
    finally:
        dialog.Destroy()


def about_text() -> str:
    return f"boardsurvey {__version__}"
