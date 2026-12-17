# boardsurvey: plugin specification

| Item | Value |
| --- | --- |
| Document status | Draft |
| Document version | 0.4.1 |
| Date | 2026-12-17 |
| Source | `README.md` (commit `2146888`) |
| Writing standard | ASD-STE100 (Simplified Technical English) |

## 1. Purpose

boardsurvey is a plugin for the KiCad PCB Editor. It helps the designer to assess and plan HDI layouts.

The plugin divides the board into a grid of square cells. For each cell, it calculates how much of the available area has copper. It calculates this value across all of the copper layers that the user selects. It then shows the result as a heatmap.

The designer uses the heatmap to find areas of high routing density. The designer can then move signals to other layers or to other areas of the board.

## 2. Scope

### 2.1 In scope

- Analysis of the board that is open in the PCB Editor.
- Analysis of all copper layers, or of a subset of copper layers that the user selects.
- A combined heatmap for all selected layers, and one heatmap for each selected layer.
- A preview window, an image file, a CSV data file, and an optional overlay on the board.
- Installation through the KiCad Plugin and Content Manager (PCM).

### 2.2 Out of scope

- Changes to tracks, vias, pads, or zones. The analysis is read-only.
- Automatic routing, or recommendations for a layer assignment.
- Analysis of the schematic.
- Electrical analysis (for example, current density, impedance, or crosstalk).
- Support for KiCad versions before 10.0 (refer to Section 4).

## 3. Terms

| Term | Definition |
| --- | --- |
| Analysis grid | A set of square cells in the board plane. All cells have the same size. |
| Grid size | The length of one side of a cell, in millimeters. |
| Cell | One square of the analysis grid. A cell goes vertically through all selected layers. |
| Selected layers | The copper layers that the user selects for the analysis. *N* is the number of selected layers. |
| Board region | The area inside the board outline, less the area of internal cutouts. KiCad defines the outline on the `Edge.Cuts` layer. |
| Board area of a cell | The area of a cell that is in the board region. |
| Obstacle | Copper that is not routing space, for example the pad of a mounting hole. Section 6.5 tells which copper is an obstacle. |
| Available area | The board area of a cell on one layer, less the obstacles on that layer. Symbol: *A*<sub>avail</sub>(cell, layer). |
| Copper area | The area of a cell, on one layer, that has copper and is not an obstacle. An area with two or more copper items is counted one time only. Symbol: *A*<sub>Cu</sub>. |
| Utilization | The ratio of copper area to available area. The value is from 0 % to 100 %. |
| Partial cell | A cell with a mean available area (mean of the selected layers) of less than 25 % of the full cell area. This occurs at the board edge, at cutouts, and at obstacles. |
| Heatmap | An image that shows the utilization of each cell as a color. |
| Overlay | A heatmap image that the plugin puts on the board as a KiCad reference image. |
| IPC API | The KiCad inter-process API. A plugin uses it to read and change the open board. |
| PCM | The KiCad Plugin and Content Manager. |

## 4. Platform and runtime

### 4.1 Why the plugin uses the IPC API

KiCad has two plugin systems:

- The SWIG Python bindings (`import pcbnew`, `ActionPlugin`). KiCad 9.0 made these bindings obsolete. The KiCad 11.0-rc1 source tree (tag of 2026-12-15) does not contain them.
- The IPC API. KiCad 9.0 added it. Plugins use the `kicad-python` library (`kipy`) and run in a separate process.

A SWIG plugin will not operate in KiCad 11. Thus, boardsurvey must use the IPC API only.

### 4.2 Requirements

| ID | Priority | Requirement |
| --- | --- | --- |
| GEN-1 | Must | The plugin must operate in KiCad 10.0 and later. |
| GEN-2 | Must | The plugin must use the IPC API through `kicad-python` 0.7.0 or later. It must not import `pcbnew`. |
| GEN-3 | Must | The plugin must operate on Windows, macOS, and Linux. |
| GEN-4 | Must | The plugin must operate with Python 3.9 and later. |
| GEN-5 | Must | Each Python dependency must be available as a binary wheel for all three platforms. KiCad installs dependencies with `pip install --only-binary :all:`. |
| GEN-6 | Must | The plugin must not list wxPython in `requirements.txt`. PyPI has no Linux wheels for wxPython. |
| GEN-7 | Must | The plugin must get wxPython from the system site-packages of the plugin environment. KiCad creates this environment with `python -m venv --system-site-packages`. |
| GEN-8 | Should | If wxPython is not available, the plugin must use the last settings, write the output files, and write a log file. Refer to ERR-7. |
| GEN-9 | Must | The analysis must not change the board. Only the overlay function (OUT-6) and the zone refill function (CAL-11) can change the board. |
| GEN-10 | Must | Each change to the board must be in one KiCad commit. The user can then use **Undo** to remove the change. |

### 4.3 Dependencies

| Package | Use | Note |
| --- | --- | --- |
| `kicad-python` (`kipy`) | Connection to KiCad, board data | Required from the first release. |
| `shapely` 2.x | Polygon union, intersection, and area | Add when the calculation is implemented. |
| `numpy` | Arrays of cell values | Add when the calculation is implemented. |
| `Pillow` | PNG output and overlay image | Add when the output is implemented. |
| wxPython | Dialog and preview window | From the KiCad Python interpreter. Do not list it in `requirements.txt`. |

### 4.4 KiCad settings

The user must turn on the API server. The menu path is **Preferences > Preferences > Plugins > Enable KiCad API**. When the user installs a package with `"runtime": "ipc"`, the PCM asks the user to turn on the API server.

On Linux, KiCad uses the system Python interpreter. The user must install the wxPython package of the distribution (for example, `python3-wxgtk4.0`).

## 5. Inputs

| ID | Priority | Input | Type | Default | Limits | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| IN-1 | Must | Board | — | The board that is open in the PCB Editor | One board | The plugin gets the board from KiCad. The user does not select a file. |
| IN-2 | Must | Copper layers | List of check boxes | All enabled copper layers | At least one layer | The list shows the layer names that the board uses (user names, if set). |
| IN-3 | Must | Grid size | Number (mm) | 1.5 mm | 0.1 mm to 50 mm, step 0.05 mm | The cells are square. |
| IN-4 | Must | Color scale | List | Red–green | Refer to Section 7 | |
| IN-5 | Must | Scale mode | Absolute, Normalized, or Manual range | Absolute | — | Refer to Section 7. Refer also to DEC-1. |
| IN-6 | Should | Include zone fills | Check box | On | — | When off, the plugin ignores copper zones. Use this to see routing density without planes. |
| IN-7 | Should | Grid origin | Board corner or KiCad grid origin | Board corner | — | Board corner is the top-left corner of the bounding box of the board region. |
| IN-8 | Should | Hide partial cells | Check box | Off | — | When on, partial cells have no color. |
| IN-9 | Should | Overlay layer | List | `Eco2.User` | Enabled non-copper user layers | Refer to OUT-6. Refer also to DEC-6. |
| IN-13 | Should | Obstacle footprints | Text: references and patterns | `H*` | — | Refer to FIL-2 and FIL-3. `H` is the reference prefix of mounting holes in the KiCad libraries. |
| IN-14 | Should | Obstacle footprint attributes | Check boxes: not in schematic, excluded from BOM, do not populate | Not in schematic: on. The others: off. | — | Refer to FIL-2. |
| IN-15 | Should | Through-hole pads | Count as copper, Obstacles, or Ignore | Count as copper | — | Refer to FIL-5. |
| IN-16 | Should | Ignore outliers | Number (% of cells at each end) | 0 % | 0 % to 10 % | Normalized mode only. Refer to Section 7.1. |
| IN-17 | Should | Manual range | Two numbers (%) | 0 % to 50 % | 0 % to 100 %. The minimum must be less than the maximum. | Manual range mode only. Refer to Section 7.1. |

| ID | Priority | Requirement |
| --- | --- | --- |
| IN-10 | Must | The plugin must reject a grid size that is out of limits. It must show the limits in the message. |
| IN-11 | Must | The plugin must reject a grid size that makes more than 1 000 000 cells. |
| IN-12 | Should | The plugin must keep the last settings for each board file. It must keep them in the user configuration folder, not in the project folder. |

## 6. Calculation

### 6.1 Board region

| ID | Priority | Requirement |
| --- | --- | --- |
| CAL-1 | Must | The plugin must make the board region from all closed shapes on the `Edge.Cuts` layer. This includes shapes in footprints. |
| CAL-2 | Must | The outermost closed contour is the board outline. Each closed contour inside it is a cutout. |
| CAL-3 | Must | If the plugin cannot make a closed outline, it must use the bounding box of all copper items. It must show a warning (ERR-5). |
| CAL-4 | Should | Non-plated holes (NPTH) must not be part of the board region. Refer to DEC-3. |

### 6.2 Analysis grid

| ID | Priority | Requirement |
| --- | --- | --- |
| CAL-5 | Must | The grid must start at the grid origin (IN-7). The grid must cover the full bounding box of the board region. |
| CAL-6 | Must | A cell is part of the result only if its available area is more than zero. |
| CAL-7 | Must | The plugin must read the geometry in KiCad internal units (nanometers). It must convert the coordinates to millimeters (64-bit floating point) for the calculation. It must show and write areas in mm² and lengths in mm. |

### 6.3 Copper area

The plugin makes one copper set for each selected layer. The copper set is the union of the items in this table.

| Item | Geometry on the layer |
| --- | --- |
| Track (straight) | A segment with round ends. The diameter of the ends is the track width. |
| Track (arc) | An arc with round ends. The diameter of the ends is the track width. |
| Via | The via pad shape on each layer where the via has copper. The hole is part of the shape. |
| Pad | The pad polygon that KiCad gives for the layer (`Board.get_pad_shapes_as_polygons`). |
| Copper zone | The filled polygons of the zone on the layer. Rule areas (keepouts) are not copper. |
| Graphic shape on a copper layer | The shape with its line width. A filled shape includes its inner area. This includes shapes in footprints. |
| Text on a copper layer | Could: the text outline. If the plugin ignores copper text, the documentation must say so. |

| ID | Priority | Requirement |
| --- | --- | --- |
| CAL-8 | Must | The copper area of a cell on a layer is: *A*<sub>Cu</sub>(cell, layer) = area(copper set(layer) ∩ cell ∩ board region − obstacles(layer)). |
| CAL-9 | Must | An area with overlapping copper items (for example, a track on a zone) must count one time only. |
| CAL-10 | Must | If a copper zone on a selected layer is not filled, the plugin must show a warning (ERR-6). |
| CAL-11 | Should | The warning must let the user refill the zones before the analysis (`Board.refill_zones`). |

### 6.4 Utilization

For each cell:

- Available area: *A*<sub>avail</sub>(cell, layer) = area(cell ∩ board region) − area(cell ∩ board region ∩ obstacles(layer))
- Combined utilization: *U*(cell) = Σ<sub>layers</sub> *A*<sub>Cu</sub>(cell, layer) / Σ<sub>layers</sub> *A*<sub>avail</sub>(cell, layer)
- Layer utilization: *U*<sub>layer</sub>(cell) = *A*<sub>Cu</sub>(cell, layer) / *A*<sub>avail</sub>(cell, layer). If *A*<sub>avail</sub>(cell, layer) = 0, the layer utilization of the cell has no value.

If there are no obstacles, *A*<sub>avail</sub> is the same on all layers, and the combined utilization is Σ<sub>layers</sub> *A*<sub>Cu</sub>(cell, layer) / (*N* × *A*<sub>avail</sub>(cell)).

Example (from the README): a board has two copper layers. One layer has a plane that covers 100 % of the board. The other layer has no copper. Each full cell then has a combined utilization of 50 %.

| ID | Priority | Requirement |
| --- | --- | --- |
| CAL-12 | Must | The plugin must calculate the combined utilization for each cell. |
| CAL-13 | Should | The plugin must calculate the layer utilization for each cell and each selected layer. |
| CAL-14 | Must | For each cell, the error must be less than 0.5 percentage points. The reference is an exact polygon calculation. A raster method is permitted if it meets this limit. |

### 6.5 Obstacles and filters

Some copper is not routing space. Examples are the pads of mounting holes, and the pads of connectors and other through-hole parts. These pads have copper on all layers. If they count as copper, their cells show 100 % on all layers. In Normalized mode, these cells then set *U*<sub>max</sub>, and the colors of the routing areas are compressed. The filters make this copper an obstacle: the plugin removes it from the available area and from the copper area.

| ID | Priority | Requirement |
| --- | --- | --- |
| FIL-1 | Should | The pads and the copper graphic shapes of an obstacle footprint are obstacles. |
| FIL-2 | Should | A footprint is an obstacle footprint if its reference matches a pattern of IN-13, or if it has an attribute that IN-14 selects. A pattern can be a full reference (`J5`) or can use `*` and `?` (`H*`). Commas, semicolons, and spaces separate the patterns. Upper and lower case are the same. |
| FIL-3 | Should | The settings dialog must have a **Use selection** button. It adds the references of the footprints that are selected in the PCB Editor to IN-13. |
| FIL-4 | Should | The result window, the PNG file, and the JSON file must show the references of the obstacle footprints. The heatmap must show the outline of the obstacles. |
| FIL-5 | Should | IN-15 sets what the plugin does with plated through-hole pads of the other footprints: count them as copper, make them obstacles, or ignore them (their area is empty board). |
| FIL-6 | Should | The obstacles of a layer must change only the cells of that layer. A cell with obstacles on all selected layers has no available area and is not in the result (CAL-6). |

## 7. Color scale

### 7.1 Scale position

The plugin changes each utilization value into a scale position *t* from 0 to 1.

- **Absolute** mode: *t* = *U*. Thus, 0 % is always at the low end and 100 % is always at the high end.
- **Normalized** mode: *t* = (*U* − *U*<sub>min</sub>) / (*U*<sub>max</sub> − *U*<sub>min</sub>). *U*<sub>min</sub> and *U*<sub>max</sub> are the lowest and highest values in the result. If *U*<sub>max</sub> = *U*<sub>min</sub>, then *t* = 0 for all cells. If IN-16 is more than 0, *U*<sub>min</sub> and *U*<sub>max</sub> are the IN-16 percentile and the (100 − IN-16) percentile of the cell values.
- **Manual range** mode: *t* = (*U* − *U*<sub>low</sub>) / (*U*<sub>high</sub> − *U*<sub>low</sub>). *U*<sub>low</sub> and *U*<sub>high</sub> come from IN-17. Use this mode to compare boards, or revisions of one board, with the same colors.

If *t* is less than 0 or more than 1, the plugin uses 0 or 1: the cell gets the color at the end of the scale.

Partial cells are part of *U*<sub>min</sub> and *U*<sub>max</sub> only if IN-8 is off. In the view of one layer, only the cells with available area on that layer are part of the range.

### 7.2 Scales

| Scale | Priority | *t* = 0 | *t* = 0.5 | *t* = 1 | Note |
| --- | --- | --- | --- | --- | --- |
| Red–green (default) | Must | `#1A9850` green | `#FFFFBF` yellow | `#D73027` red | Red is high utilization. |
| Viridis | Should | `#440154` | `#21918C` | `#FDE725` | For users with red-green color blindness. |
| Grayscale | Could | `#FFFFFF` | `#808080` | `#000000` | For black-and-white print. |

The plugin must use linear interpolation in sRGB between the stops of a scale.

| ID | Priority | Requirement |
| --- | --- | --- |
| COL-1 | Must | Each image must have a legend. The legend shows the scale and the values at its two ends. |
| COL-2 | Must | In Normalized mode, the legend must show the real values of *U*<sub>min</sub> and *U*<sub>max</sub>. |
| COL-3 | Must | A cell that is not in the result has no color. |
| COL-4 | Should | The legend must show when cells are outside the range of the scale: the end label starts with `>=` or `<=`. |

## 8. Outputs

| ID | Priority | Output | Description |
| --- | --- | --- | --- |
| OUT-1 | Must | Preview window | Shows the heatmap, the board outline, and the legend. |
| OUT-2 | Should | View selector | Selects the combined heatmap or the heatmap of one layer. |
| OUT-3 | Should | Cell values | When the pointer is on a cell, the window shows the cell position, the combined utilization, and each layer utilization. |
| OUT-4 | Must | Statistics | Minimum, maximum, and mean utilization. Number of cells. The five cells with the highest utilization. |
| OUT-5 | Must | PNG file | The heatmap, the board outline, the legend, and a title. The title shows the board name, the date, and the settings. |
| OUT-6 | Should | Board overlay | A reference image of the heatmap on the overlay layer (IN-9). |
| OUT-7 | Must | CSV file | One row for each cell in the result. Refer to Section 8.2. |
| OUT-8 | Could | JSON file | The settings, the statistics, and the plugin version. |

### 8.1 File names

The default folder is the project folder of the board. The default file name is `<board name>-boardsurvey.<extension>`. The user can change the folder and the name.

### 8.2 CSV columns

| Column | Unit | Description |
| --- | --- | --- |
| `col` | — | Column index. 0 is the left column. |
| `row` | — | Row index. 0 is the top row. |
| `x_min_mm`, `y_min_mm`, `x_max_mm`, `y_max_mm` | mm | Cell limits in KiCad board coordinates. The Y axis goes down. |
| `available_mm2` | mm² | Mean available area of the selected layers. Without obstacles, this is the board area of the cell. |
| `partial` | 0 or 1 | 1 if the cell is a partial cell. |
| `utilization_pct` | % | Combined utilization. |
| `<layer name>_pct` | % | Layer utilization. One column for each selected layer. Empty if the layer has no available area in the cell. |

The plugin must write numbers with a period as the decimal separator. It must write values in percent with three decimal places.

### 8.3 Board overlay

| ID | Priority | Requirement |
| --- | --- | --- |
| OVL-1 | Should | The overlay must align with the analysis grid. The position error must be less than 1 % of the grid size. |
| OVL-2 | Should | Cells in the result must have 60 % opacity. Other areas must be transparent. |
| OVL-3 | Should | The image must have a minimum of 8 pixels for each cell side. The longest image side must not be more than 4096 pixels. |
| OVL-4 | Should | The board must have one boardsurvey overlay at a time. A new overlay replaces the previous overlay. |
| OVL-5 | Should | The window must have a **Remove overlay** button. |
| OVL-6 | Should | The overlay must be in one commit (GEN-10). |

KiCad does not plot reference images. Thus, the overlay does not change the fabrication outputs. The KiCad API can create reference images from KiCad 10.0.1 (`kipy` 0.7.0). Do a test of OVL-1 in the first prototype.

## 9. User interface

### 9.1 Start

The user clicks the boardsurvey button on the PCB Editor toolbar. The user can also use **Tools > External Plugins > Survey copper density**. KiCad then starts the plugin in a separate process.

### 9.2 Settings dialog

The dialog shows the inputs of Section 5 and these buttons:

- **All** and **None**: select all copper layers, or no copper layers.
- **Use selection**: adds the selected footprints to IN-13 (FIL-3).
- **Analyze**: starts the calculation.
- **Cancel**: stops the calculation, or closes the dialog.

The dialog has two columns: the analysis settings at the left, and the color scale and obstacle settings at the right.

During the calculation, the dialog shows a progress bar. The user interface must not freeze. The user can stop the calculation at any time.

### 9.3 Result window

The window shows the outputs OUT-1 to OUT-4 and these buttons:

- **Export PNG**
- **Export CSV**
- **Place overlay**
- **Remove overlay**
- **Settings**: goes back to the settings dialog.
- **Close**

The window must not block the PCB Editor. The user can continue to work in KiCad while the window is open. The result does not update automatically. The user must click **Analyze** again after a change to the board.

## 10. Errors and messages

| ID | Condition | Plugin action |
| --- | --- | --- |
| ERR-1 | The plugin cannot connect to KiCad. | Show: "Cannot connect to KiCad. Turn on the API server in Preferences > Plugins." Stop. |
| ERR-2 | No board is open in the PCB Editor. | Show: "Open a board in the PCB Editor, then try again." Stop. |
| ERR-3 | KiCad is older than 10.0. | Show the KiCad version and the minimum version. Stop. |
| ERR-4 | No layer is selected, or the grid size is out of limits. | Show the problem in the dialog. Do not start the calculation. |
| ERR-5 | The board outline is not closed. | Show a warning. Use the bounding box of the copper (CAL-3). |
| ERR-6 | A copper zone on a selected layer is not filled. | Show a warning with the zone name. Let the user refill the zones, continue, or stop. |
| ERR-7 | wxPython is not available. | Write the PNG and CSV files to the project folder with the last settings (GEN-8). Write the reason in the log file. |
| ERR-8 | A file cannot be written. | Show the path and the operating system error. |

Each message must tell the user what to do. A message must not show only a Python traceback. The plugin must write the full traceback to the log file.

The log file is `boardsurvey.log` in the boardsurvey folder of the user configuration folder. Each message that refers to the log file must show its path.

## 11. Performance

| ID | Priority | Requirement |
| --- | --- | --- |
| PRF-1 | Must | Reference board: 100 mm × 80 mm, 6 copper layers, 2000 track segments, 500 vias, filled zones on 2 layers. With a 1.5 mm grid, the full analysis must take less than 10 s. The reference computer is a laptop made in 2020 or later. |
| PRF-2 | Should | The plugin must read board data with a small number of API calls. For example, it must get all pad polygons for a layer in one call. |
| PRF-3 | Must | The plugin must not keep the KiCad user interface busy during the calculation. It must read the board data first, then calculate in its own process. |

## 12. Software architecture

```
package/plugins/
├── plugin.json          KiCad IPC plugin manifest
├── requirements.txt     Python dependencies (binary wheels only)
├── main.py              Entry point that KiCad starts
├── icons/               Toolbar icons (light and dark, 24 px and 48 px)
└── boardsurvey/
    ├── __init__.py      Version
    ├── app.py           Start-up, connection, error handling, and the main flow
    ├── kicad_io.py      Reads the board through kipy. Makes plain geometry objects.
    ├── model.py         Board data and settings (data classes)
    ├── geometry.py      Strokes, arcs, circles, and polygon repair
    ├── outline.py       Makes the board region from Edge.Cuts shapes
    ├── grid.py          Makes the grid. Calculates the cell areas.
    ├── analysis.py      Makes the copper set for each layer. Calculates the utilization and the statistics.
    ├── colormap.py      Scales and scale modes
    ├── render.py        PNG images and overlay images
    ├── export.py        CSV and JSON files
    ├── overlay.py       Puts the overlay on the board and removes it
    ├── settings.py      Keeps the last settings
    └── ui.py            wxPython dialog and result window
```

Rules:

- Only `app.py`, `kicad_io.py`, and `overlay.py` can import `kipy`.
- Only `app.py` and `ui.py` can import `wx`.
- The other modules must operate without KiCad and without wxPython. Unit tests use them directly.

### 12.1 Implementation notes

| Topic | Implementation |
| --- | --- |
| Geometry | The plugin uses shapely 2 (GEOS). `kicad_io.py` reads the board and converts the coordinates to mm (CAL-7). |
| Arcs | An arc becomes a line with points. The maximum distance between the line and the arc is 0.001 mm. |
| Circles | A circle (round track end, via pad, circle shape) becomes a polygon with 64 sides. Its area is 0.16 % less than the area of the circle. The effect on a cell is much less than the CAL-14 limit. |
| Cell areas | Exact polygon intersection, not a raster method (CAL-14). The plugin divides the grid into two blocks again and again, and cuts the geometry at each step. A block that is fully copper (or fully board) gets full cells without more steps. |
| Zone fills | KiCad gives the zone fills as "fractured" polygons. The plugin repairs them before the union. |
| Pad layers | KiCad 10 gives a pad shape for each layer that the plugin asks for, also for a layer where the pad has no copper (`API_HANDLER_PCB::handleGetPadShapeAsPolygon` does not check the layer). The kicad-python documentation says that such a pad gets no shape. Thus, the plugin first asks KiCad on which layers each pad has copper (`Board.check_padstack_presence_on_layers`, which uses `PAD::FlashLayer`), in one call. Then it asks for the shapes of only those pads on each layer. If the presence call fails, the plugin uses the layer set of each pad. Version 0.3.0 did not do this, and the pads of all layers were copper on each layer. |
| Pad groups | `Board.get_pad_shapes_as_polygons` does not tell which pad a polygon is for. Thus, the plugin sends the pads of obstacle footprints, the through-hole pads, and the other pads in separate calls: a maximum of three calls for each layer, plus one presence call (PRF-2). |
| Footprint of a pad | The plugin uses the pad list of each footprint (`FootprintInstance.definition.pads`). `Pad.parent` needs KiCad 10.0.6. |
| Threads | The plugin calculates the layers in parallel threads. GEOS lets threads operate at the same time. |
| Statistics | "Mean of cells" is the mean of the cell values. "Overall" is the total copper area divided by *N* × the total available area. |
| Overlay | The PNG file has 300 pixels per inch. KiCad uses this value for the natural size of the image. The plugin sets the image scale so that the image width is the grid width. The image position is the center of the grid. |
| Time | Synthetic PRF-1 board, test computer with 4 processor cores: 2.6 s with a 1.5 mm grid, 9 s with 0.5 mm, 27 s with 0.2 mm. The progress window has a **Cancel** button. |

### 12.2 Known limits

- Text on copper layers is not part of the copper set (Section 6.3). The result window shows a warning with the number of text items.
- A rectangle with round corners is calculated with sharp corners.
- Teardrops are routing copper, not zones. When **Include zone fills** is off, the teardrops stay in the result.
- A via pad is a circle with the diameter that the padstack gives for the layer.
- **Use selection** adds references. Footprints that have the same reference (for example `REF**`) all become obstacles.
- Rule areas (keepouts) are not obstacles yet.
- Copper zones that fill around an obstacle footprint are counted as copper. Only the copper of the footprint is an obstacle.
- Copper zones in footprints are not tested.
- The tests use the real `kipy` data classes and a fake board. The tests in a real KiCad (AT-8 to AT-12, OVL-1) are not done yet.

## 13. Packaging and distribution

### 13.1 Package

| Item | Value |
| --- | --- |
| Package identifier | `com.github.loganrf.boardsurvey` |
| Package type | `plugin` |
| Runtime | `ipc` |
| Minimum KiCad version | `10.0` |
| License | MIT |
| Install folder | `<KiCad 3rd party folder>/plugins/com_github_loganrf_boardsurvey/` |

The package archive has this layout. KiCad requires it.

```
boardsurvey-<version>.zip
├── metadata.json        PCM metadata (one version entry)
├── plugins/             Contents of package/plugins/
└── resources/
    └── icon.png         64 px × 64 px package icon
```

### 13.2 Version numbers

- The version is in `package/metadata.json`. This is the only source of the version number.
- `boardsurvey.__version__` must be the same value. The build tool examines this.
- The release tag is `v<version>`, for example `v0.2.0`. The release workflow stops if the tag and the version are different.
- Use the status `development` before the analysis is complete. Use `testing` for a release candidate. Use `stable` after the acceptance tests pass.

### 13.3 PCM repository

The release workflow publishes a PCM repository on the `pcm` branch of the GitHub repository. The user adds this URL in the PCM:

```
https://raw.githubusercontent.com/loganrf/boardsurvey/pcm/repository.json
```

The `pcm` branch has these files. The build tool makes them. Do not edit them manually.

| File | Content |
| --- | --- |
| `repository.json` | Repository name, maintainer, and the URL, SHA-256, and time of the two files below. |
| `packages.json` | The package metadata and all released versions. Each version has a download URL, SHA-256, and sizes. |
| `resources.zip` | `com.github.loganrf.boardsurvey/icon.png` |

The package archives are assets of the GitHub releases.

## 14. Acceptance tests

| ID | Test | Expected result |
| --- | --- | --- |
| AT-1 | Two-layer board, 30 mm × 30 mm. A zone covers all of `F.Cu`. `B.Cu` has no copper. Grid 1.5 mm. Both layers selected. | Each cell that is not at the board edge: 50.000 % ± 0.5. |
| AT-2 | Board of AT-1. Select only `F.Cu`. Then select only `B.Cu`. | 100 % for each cell that is not at the board edge. Then 0 % for each cell. |
| AT-3 | Board of AT-1. Add a track on `F.Cu` over the zone. | Result does not change (CAL-9). |
| AT-4 | One layer. One straight track, 0.2 mm wide, through the center of a 1.5 mm cell, parallel to the X axis. | Utilization of the cell: 0.2 × 1.5 / 2.25 = 13.333 % ± 0.5. |
| AT-5 | A cell is half inside the board outline. | Available area: 1.125 mm². The cell is not a partial cell. |
| AT-6 | Normalized mode. The results are from 20 % to 60 %. | A 20 % cell is green. A 60 % cell is red. A 40 % cell is yellow. |
| AT-7 | Absolute mode, same board as AT-6. | A 20 % cell has *t* = 0.2. A 60 % cell has *t* = 0.6. |
| AT-8 | Add the repository URL in the PCM of KiCad 10. Install boardsurvey. Do this on Windows, macOS, and Linux. | The boardsurvey button is on the PCB Editor toolbar. |
| AT-9 | Install the package archive with **Install from File**. | Same result as AT-8. |
| AT-10 | Publish a new version. Click **Check for updates** in the PCM. | The PCM shows the update. |
| AT-11 | Place an overlay. Use **Undo**. | The overlay is removed. No other change. |
| AT-12 | Run AT-1 and AT-8 in KiCad 11. | Same results. |
| AT-13 | Do the PRF-1 test. | Analysis time is less than 10 s. |
| AT-14 | Board of AT-1 with a plated mounting hole `H1` (6 mm pad on both layers). Normalized mode. | With the default filters, the mounting hole cells are not in the result, and *U*<sub>max</sub> is the same as without the mounting hole. With `H1` removed from IN-13, *U*<sub>max</sub> is 100 %. |
| AT-15 | An obstacle covers one cell on `F.Cu` only. `B.Cu` has copper on 50 % of the cell. | Combined utilization of the cell: 50 %. The `F.Cu` utilization of the cell has no value. |
| AT-16 | Manual range 60 % to 90 %. Cells from 50 % to 100 %. | A 75 % cell has *t* = 0.5. The legend shows `<= 60.0 %` and `>= 90.0 %`. |
| AT-17 | Select two footprints in the PCB Editor. Click **Use selection**. | IN-13 shows their references. |

## 15. Design decisions

The project owner accepted these decisions on 2026-12-16. To change a decision, change this table and the requirements that refer to it.

| ID | Question | Decision |
| --- | --- | --- |
| DEC-1 | Which scale mode is the default? The README does not say. | Absolute, because the colors then have the same meaning on all boards. |
| DEC-2 | Must planes count as utilization? Planes make large areas show 100 %. | Yes, as in the README example. IN-6 lets the user exclude zones. |
| DEC-3 | Must NPTH holes and plated holes reduce the available area? | Plated holes are part of the pad or via copper. NPTH holes are not part of the board region. |
| DEC-4 | Must the copper area include the clearance around each item? This shows routing channels better. | No. A later version can add a "clearance" option. |
| DEC-5 | Must the plugin support KiCad 9? | No. KiCad 9 does not have all the necessary API calls (for example, reference images). |
| DEC-6 | Which layer is the default overlay layer? | `Eco2.User`, because all boards have it and few designers use it. |

## 16. References

- KiCad PCM package schema: `https://go.kicad.org/pcm/schemas/v1` (source: `kicad/pcm/schemas/pcm.v1.schema.json` in the KiCad repository).
- KiCad IPC plugin schema: `https://go.kicad.org/api/schemas/v1` (source: `api/schemas/api.v1.schema.json` in the KiCad repository).
- kicad-python documentation: `https://docs.kicad.org/kicad-python-main/`.
- KiCad IPC API for add-on developers: `https://dev-docs.kicad.org/en/apis-and-binding/ipc-api/`.
