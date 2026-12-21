"""Shared helpers for Batch core tests (small fake labelme JSON datasets)."""
import json
import os
from pathlib import Path

SAMPLES = Path(__file__).resolve().parent / "samples"


def shape(label="cat", points=((0, 0), (10, 10)), shape_type="rectangle", **extra):
    data = {
        "label": label,
        "points": [[float(x), float(y)] for x, y in points],
        "group_id": None,
        "description": "",
        "shape_type": shape_type,
        "flags": {},
        "mask": None,
    }
    data.update(extra)
    return data


def label_data(shapes=None, image_path="img.png", **extra):
    data = {
        "version": "5.4.1",
        "flags": {},
        "shapes": list(shapes or []),
        "imagePath": image_path,
        "imageData": None,
        "imageHeight": 32,
        "imageWidth": 32,
    }
    data.update(extra)
    return data


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return str(path)


def make_png(path, size=(32, 32), color=(128, 128, 128)):
    from PIL import Image

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(str(path))
    return str(path)


def make_frame(folder, name, shapes=None, json_data=None, with_image=True, write=True):
    """Create ``<folder>/<name>`` image and sidecar ``.json`` label file.

    Returns (image_path, json_path) as strings.
    """
    folder = Path(folder)
    image = folder / name
    if with_image and not image.exists():
        make_png(image)
    json_path = image.with_suffix(".json")
    if write:
        data = json_data if json_data is not None else label_data(
            shapes, image_path=image.name
        )
        write_json(json_path, data)
    return str(image), str(json_path)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def list_backups(json_path):
    root = os.path.join(os.path.dirname(str(json_path)), ".labelme_batch_backup")
    if not os.path.isdir(root):
        return []
    stem = os.path.splitext(os.path.basename(str(json_path)))[0] + "."
    return sorted(
        os.path.join(root, name)
        for name in os.listdir(root)
        if name.startswith(stem) and name.endswith(".json")
    )


def list_temp_files(folder):
    return [
        name
        for name in os.listdir(str(folder))
        if name.startswith(".tmp_labelme_batch_")
    ]
