"""Real kipy objects and a fake kipy Board for the tests.

The items are kipy wrapper objects made from KiCad protobuf messages, so the
tests use the real kipy classes. Only the Board (the connection to KiCad)
is fake.
"""

import uuid

from kipy.board_types import (ArcTrack, BoardShape, FootprintInstance, Pad, ReferenceImage, Track,
                              Via, Zone)
from kipy.board_types import to_concrete_board_shape
from kipy.geometry import PolygonWithHoles, Vector2
from kipy.proto.board import board_types_pb2 as bt
from kipy.proto.common.types import base_types_pb2 as base
from kipy.util import pack_any
from kipy.util.board_layer import COPPER_LAYERS

BL = bt.BoardLayer
F, B = BL.BL_F_Cu, BL.BL_B_Cu
IN1, IN2 = BL.BL_In1_Cu, BL.BL_In2_Cu
EDGE = BL.BL_Edge_Cuts


def nm(value_mm):
    return int(round(value_mm * 1e6))


def _xy(message, point):
    message.x_nm, message.y_nm = nm(point[0]), nm(point[1])


def _id(message):
    message.id.value = str(uuid.uuid4())


def track(layer, start, end, width):
    p = bt.Track()
    _id(p)
    _xy(p.start, start)
    _xy(p.end, end)
    p.width.value_nm = nm(width)
    p.layer = layer
    return Track(p)


def arc_track(layer, start, mid, end, width):
    p = bt.Arc()
    _id(p)
    _xy(p.start, start)
    _xy(p.mid, mid)
    _xy(p.end, end)
    p.width.value_nm = nm(width)
    p.layer = layer
    return ArcTrack(p)


def via(center, diameter, drill=0.2, start=F, end=B, sizes=None,
        mode=bt.PadStackType.PST_NORMAL):
    """sizes: {layer: diameter} for FRONT_INNER_BACK or CUSTOM padstacks."""
    p = bt.Via()
    _id(p)
    _xy(p.position, center)
    stack = p.pad_stack
    stack.type = mode
    stack.drill.start_layer = start
    stack.drill.end_layer = end
    stack.drill.diameter.x_nm = stack.drill.diameter.y_nm = nm(drill)
    for layer, size in (sizes or {F: diameter}).items():
        entry = stack.copper_layers.add()
        entry.layer = layer
        entry.shape = bt.PadStackShape.PSS_CIRCLE
        entry.size.x_nm = entry.size.y_nm = nm(size)
    return Via(p)


def pad(center, size, layers=(F,), pad_type=bt.PadType.PT_SMD, drill=None,
        drill_shape=bt.DrillShape.DS_CIRCLE, angle=0.0):
    """A rectangular pad. The fake board returns its rectangle as the pad polygon."""
    p = bt.Pad()
    _id(p)
    p.type = pad_type
    _xy(p.position, center)
    stack = p.pad_stack
    stack.type = bt.PadStackType.PST_NORMAL
    stack.layers.extend(layers)
    stack.angle.value_degrees = angle
    entry = stack.copper_layers.add()
    entry.layer = F
    entry.shape = bt.PadStackShape.PSS_RECTANGLE
    _xy(entry.size, size)
    if drill is not None:
        stack.drill.diameter.x_nm, stack.drill.diameter.y_nm = nm(drill[0]), nm(drill[1])
        stack.drill.shape = drill_shape
    return Pad(p)


def _polygon(message, outline, holes=()):
    for point in outline:
        _xy(message.outline.nodes.add().point, point)
    message.outline.closed = True
    for hole in holes:
        ring = message.holes.add()
        for point in hole:
            _xy(ring.nodes.add().point, point)
        ring.closed = True


def zone(fills, layers=None, filled=True, zone_type=bt.ZoneType.ZT_COPPER, name=""):
    """fills: {layer: [(outline, holes), ...]}"""
    p = bt.Zone()
    _id(p)
    p.type = zone_type
    p.name = name
    p.layers.extend(layers if layers is not None else list(fills))
    p.filled = filled
    outline = p.outline.polygons.add()
    _polygon(outline, [(0, 0), (1, 0), (1, 1)])
    for layer, polygons in fills.items():
        entry = p.filled_polygons.add()
        entry.layer = layer
        for outline_points, holes in polygons:
            _polygon(entry.shapes.polygons.add(), outline_points, holes)
    return Zone(p)


def _shape(layer, width=0.0, filled=False):
    p = bt.BoardGraphicShape()
    _id(p)
    p.layer = layer
    p.shape.attributes.stroke.width.value_nm = nm(width)
    p.shape.attributes.fill.fill_type = (base.GraphicFillType.GFT_FILLED if filled
                                         else base.GraphicFillType.GFT_UNFILLED)
    return p


def segment(layer, start, end, width=0.1):
    p = _shape(layer, width)
    _xy(p.shape.segment.start, start)
    _xy(p.shape.segment.end, end)
    return to_concrete_board_shape(BoardShape(p))


def arc(layer, start, mid, end, width=0.1):
    p = _shape(layer, width)
    _xy(p.shape.arc.start, start)
    _xy(p.shape.arc.mid, mid)
    _xy(p.shape.arc.end, end)
    return to_concrete_board_shape(BoardShape(p))


def circle(layer, center, radius, width=0.1, filled=False):
    p = _shape(layer, width, filled)
    _xy(p.shape.circle.center, center)
    _xy(p.shape.circle.radius_point, (center[0] + radius, center[1]))
    return to_concrete_board_shape(BoardShape(p))


def rectangle(layer, top_left, bottom_right, width=0.1, filled=False):
    p = _shape(layer, width, filled)
    _xy(p.shape.rectangle.top_left, top_left)
    _xy(p.shape.rectangle.bottom_right, bottom_right)
    return to_concrete_board_shape(BoardShape(p))


def rectangle_outline(x0, y0, x1, y1):
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    return [segment(EDGE, a, b) for a, b in zip(corners, corners[1:])]


def footprint(reference, items=(), library="Lib:Part", not_in_schematic=False,
              exclude_from_bom=False, dnp=False):
    """A real kipy FootprintInstance. items: pads and graphic shapes in board coordinates."""
    p = bt.FootprintInstance()
    _id(p)
    p.reference_field.text.text.text = reference
    p.definition.id.library_nickname, p.definition.id.entry_name = library.split(":")
    p.attributes.not_in_schematic = not_in_schematic
    p.attributes.exclude_from_bill_of_materials = exclude_from_bom
    p.attributes.do_not_populate = dnp
    for item in items:
        p.definition.items.append(pack_any(item.proto))
    return FootprintInstance(p)


def mounting_hole(reference, center, pad_size=6.0, drill=3.2, layers=(F, B), **attributes):
    """A plated mounting hole: one through-hole pad on all copper layers."""
    hole = pad(center, (pad_size, pad_size), layers=layers, pad_type=bt.PadType.PT_PTH,
               drill=(drill, drill))
    return footprint(reference, [hole], library="MountingHole:MountingHole_3.2mm_M3_Pad",
                     **attributes)


class FakeBoard:
    """The subset of kipy.board.Board that boardsurvey uses."""

    def __init__(self, layers=(F, B), tracks=(), vias=(), pads=(), zones=(), shapes=(),
                 footprints=(), name="test.kicad_pcb", project_dir="/projects/test",
                 layer_names=None, extra_layers=(BL.BL_Eco2_User, BL.BL_Dwgs_User)):
        self.layers = list(layers)
        self.extra_layers = list(extra_layers)
        self.tracks, self.vias, self.pads = list(tracks), list(vias), list(pads)
        self.zones, self.shapes, self.footprints = list(zones), list(shapes), list(footprints)
        self.reference_images = []
        self.selection = []
        self.name = name
        self.layer_names = layer_names or {}
        self.document = base.DocumentSpecifier(board_filename=name)
        self.document.project.path = project_dir
        self.calls = []
        self.open_commits = 0

    # Layers
    def get_enabled_layers(self):
        return self.layers + self.extra_layers

    def get_layer_name(self, layer):
        from kipy.util.board_layer import canonical_name
        return self.layer_names.get(layer, canonical_name(layer))

    def get_origin(self, origin_type):
        return Vector2.from_xy(nm(1.0), nm(1.0))

    # Items
    def get_tracks(self):
        return self.tracks

    def get_vias(self):
        return self.vias

    def get_pads(self):
        return self.pads + [p for f in self.footprints for p in f.definition.pads]

    def get_zones(self):
        return self.zones

    def get_shapes(self):
        return self.shapes

    def get_footprints(self):
        return self.footprints

    def get_text(self):
        return []

    def get_reference_images(self):
        return list(self.reference_images)

    def get_selection(self, types=None):
        self.calls.append("get_selection")
        return list(self.selection)

    def check_padstack_presence_on_layers(self, items, layers):
        """As KiCad 10 (PAD::FlashLayer, PCB_VIA::FlashLayer): copper on the layer or not."""
        self.calls.append("check_padstack_presence_on_layers")
        order = {layer: i for i, layer in enumerate(COPPER_LAYERS)}
        result = {}
        for item in items:
            if isinstance(item, Pad):
                copper = item.pad_type != bt.PadType.PT_NPTH
                result[item] = {layer: copper and layer in item.padstack.layers for layer in layers}
                continue
            drill = item.padstack.drill
            low, high = sorted((order[drill.start_layer], order[drill.end_layer]))
            result[item] = {layer: low <= order[layer] <= high for layer in layers}
        return result

    def get_pad_shapes_as_polygons(self, pads, layer):
        """As KiCad 10: a shape for each pad, also on a layer where the pad has no copper.

        The kipy documentation says that a pad without a shape on the layer
        gets no entry. KiCad 10 does not check the layer
        (API_HANDLER_PCB::handleGetPadShapeAsPolygon).
        """
        self.calls.append(("get_pad_shapes_as_polygons", layer))
        polygons = []
        for p in pads:
            size = p.padstack.copper_layers[0].size
            cx, cy = p.position.x, p.position.y
            hx, hy = size.x // 2, size.y // 2
            message = base.PolygonWithHoles()
            for x, y in ((cx - hx, cy - hy), (cx + hx, cy - hy), (cx + hx, cy + hy), (cx - hx, cy + hy)):
                node = message.outline.nodes.add()
                node.point.x_nm, node.point.y_nm = x, y
            message.outline.closed = True
            polygons.append(PolygonWithHoles(message))
        return polygons

    # Changes
    def begin_commit(self):
        self.open_commits += 1
        self.calls.append("begin_commit")
        return object()

    def push_commit(self, commit, message=""):
        self.open_commits -= 1
        self.calls.append(("push_commit", message))

    def drop_commit(self, commit):
        self.open_commits -= 1
        self.calls.append("drop_commit")

    def create_items(self, items):
        items = [items] if not isinstance(items, list) else items
        created = []
        for item in items:
            proto = type(item.proto)()
            proto.CopyFrom(item.proto)
            proto.id.value = str(uuid.uuid4())
            copy = ReferenceImage(proto)
            self.reference_images.append(copy)
            created.append(copy)
        self.calls.append("create_items")
        return created

    def remove_items(self, items):
        ids = {i.id.value for i in (items if isinstance(items, list) else [items])}
        self.reference_images = [i for i in self.reference_images if i.id.value not in ids]
        self.calls.append("remove_items")


