"""Put the heatmap on the board as a reference image, and remove it.

Refer to docs/SPEC.md, OUT-6 and section 8.3. KiCad does not plot reference
images, so the overlay does not change the fabrication outputs. Each change
is one commit, so Undo in KiCad removes it (GEN-10, OVL-6).
"""

from __future__ import annotations

import logging
from typing import List, Optional, Tuple

from kipy.board_types import ReferenceImage
from kipy.geometry import Vector2
from kipy.proto.board.board_types_pb2 import BoardLayer
from kipy.util.board_layer import canonical_name

from . import settings as stored
from .analysis import Result
from .render import overlay_image

log = logging.getLogger("boardsurvey")

STORE_KEY = "overlays"  # Board file -> IDs of the boardsurvey reference images
FIXED_USER_LAYERS = ("Dwgs.User", "Cmts.User", "Eco1.User", "Eco2.User")


def overlay_layers(board) -> List[Tuple[int, str, str]]:
    """Return (layer id, canonical name, user name) of the layers that can hold the overlay."""
    layers = []
    for layer in board.get_enabled_layers():
        name = canonical_name(layer)
        if name in FIXED_USER_LAYERS or name.startswith("User."):
            try:
                user_name = board.get_layer_name(layer)
            except Exception:
                user_name = name
            layers.append((int(layer), name, user_name))
    return layers


def find_layer(board, name: str) -> Optional[int]:
    """Return the layer id for a canonical or user layer name."""
    for layer, canonical, user_name in overlay_layers(board):
        if name in (canonical, user_name):
            return layer
    return None


def _stored_ids(board_key: str) -> List[str]:
    data = stored.load_value(STORE_KEY, {})
    ids = data.get(board_key, []) if isinstance(data, dict) else []
    return [i for i in ids if isinstance(i, str)]


def _store_ids(board_key: str, ids: List[str]) -> None:
    data = stored.load_value(STORE_KEY, {})
    if not isinstance(data, dict):
        data = {}
    data[board_key] = ids
    stored.save_value(STORE_KEY, data)


def _ours(board, board_key: str) -> list:
    ids = set(_stored_ids(board_key))
    if not ids:
        return []
    return [image for image in board.get_reference_images() if image.id.value in ids]


def place(board, result: Result, layer_name: str, board_key: str,
          index: Optional[int] = None) -> str:
    """Put the heatmap on the board. Replace the previous boardsurvey overlay (OVL-4).

    Return the ID of the new reference image. Raises ValueError if the layer
    is not available.
    """
    layer = find_layer(board, layer_name)
    if layer is None:
        raise ValueError(f"The layer {layer_name} is not enabled on this board. "
                         "Select an enabled user layer.")

    picture = overlay_image(result, index)
    image = ReferenceImage()
    image.layer = layer
    image.position = Vector2.from_xy(int(round(picture.center_mm[0] * 1e6)),
                                     int(round(picture.center_mm[1] * 1e6)))
    image.image_scale = picture.scale
    image.image_data = picture.png

    commit = board.begin_commit()
    try:
        old = _ours(board, board_key)
        if old:
            board.remove_items(old)
        created = board.create_items(image)
        board.push_commit(commit, "boardsurvey heatmap overlay")
    except Exception:
        board.drop_commit(commit)
        raise

    new_id = created[0].id.value if created else ""
    _store_ids(board_key, [new_id] if new_id else [])
    log.info("Overlay placed on %s (%d x %d px, scale %.4f)", BoardLayer.Name(layer),
             picture.size_px[0], picture.size_px[1], picture.scale)
    return new_id


def remove(board, board_key: str) -> int:
    """Remove the boardsurvey overlay from the board. Return the number of images removed."""
    old = _ours(board, board_key)
    if old:
        commit = board.begin_commit()
        try:
            board.remove_items(old)
            board.push_commit(commit, "Remove boardsurvey heatmap overlay")
        except Exception:
            board.drop_commit(commit)
            raise
    _store_ids(board_key, [])
    return len(old)
