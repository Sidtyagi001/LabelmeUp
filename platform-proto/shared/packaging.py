"""Shared, deterministic packaging helpers for labelme dataset uploads.

This module is Qt-free and stdlib-only.  It is used by the backend (canonical
package validation, merge verification) and by ``labelme-batch`` (packaging a
work folder and splitting it into upload parts).

Canonical dataset zip layout (``labelme-dataset-v1``)::

    manifest.json
    <dataset_slug>/<relative image path...>
    <dataset_slug>/<relative labelme json path...>

Every zip entry gets the same fixed timestamp (2020-01-01 00:00:00 UTC as a DOS
timestamp) and fixed permissions; entries are sorted, so packaging the same
folder twice produces byte-identical archives.  Only safe relative POSIX paths
are allowed (no absolute paths, backslashes, drive letters, empty/./.. segments
or control characters).

Review merges (``labelme-review-merged-v1``) place each canonical package in
its own side-by-side folder::

    manifest.json
    <folder_label>/manifest.json
    <folder_label>/<dataset_slug>/...

so a lead can unzip the review download and open several labelme folders next
to each other.
"""
import hashlib
import io
import json
import posixpath
import re
import zipfile
from pathlib import Path, PurePosixPath

DATASET_FORMAT = "labelme-dataset-v1"
MERGED_FORMAT = "labelme-review-merged-v1"
MANIFEST_NAME = "manifest.json"
FIXED_ZIP_DATETIME = (2020, 1, 1, 0, 0, 0)
DEFAULT_MAX_PART_BYTES = 8 * 1024 * 1024
MAX_ZIP_FILES = 10000
MAX_ZIP_TOTAL_BYTES = 1024 * 1024 * 1024  # 1 GiB uncompressed
MAX_JSON_BYTES = 16 * 1024 * 1024

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")
_IGNORED_DIRS = {".git", "__pycache__", ".labelme_batch_backup", ".pytest_cache"}
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class PackagingError(ValueError):
    """Invalid files, archive layout, or package data."""


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def normalize_relpath(path):
    """Validate and return a safe relative POSIX path (no leading ``/``)."""
    if not isinstance(path, str):
        raise PackagingError("Path must be a string")
    value = path.strip()
    if not value:
        raise PackagingError("Path is empty")
    if len(value) > 320:
        raise PackagingError("Path is too long: {}".format(value[:80]))
    if "\\" in value:
        raise PackagingError("Backslashes are not allowed in paths: {}".format(value))
    if value.startswith("/"):
        raise PackagingError("Absolute paths are not allowed: {}".format(value))
    if _DRIVE_RE.match(value):
        raise PackagingError("Drive-letter paths are not allowed: {}".format(value))
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise PackagingError("Path contains control characters")
    if ":" in value:
        raise PackagingError("Colons are not allowed in paths: {}".format(value))
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise PackagingError("Path contains an unsafe segment: {}".format(value))
    if any(part != part.rstrip(" .") for part in parts):
        raise PackagingError("Path segments must not end with spaces or dots: {}".format(value))
    return "/".join(parts)


def safe_slug(name, default="dataset", max_length=80):
    """Return a single safe path segment derived from ``name``."""
    text = (name or "").strip()
    slug = _SAFE_SLUG_RE.sub("_", text).strip("._-")
    if not slug:
        slug = default
    slug = slug[:max_length].rstrip("._-") or default
    if slug in (".", ".."):
        return default
    return slug


def safe_folder_label(label, default="batch", max_length=120):
    """Safe single-segment folder label used in merged review archives."""
    return safe_slug(label, default=default, max_length=max_length)


def is_image_name(name):
    return PurePosixPath(name).suffix.lower() in IMAGE_EXTENSIONS


def _json_bytes(value, pretty=False):
    if pretty:
        return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def deterministic_zip_bytes(entries):
    """Build a deterministic deflate zip from ``{relative_path: bytes}``."""
    if not isinstance(entries, dict):
        raise PackagingError("Zip entries must be a mapping")
    if not entries:
        raise PackagingError("Zip package is empty")
    if len(entries) > MAX_ZIP_FILES:
        raise PackagingError("Zip package has too many files")
    normalized = {}
    seen_lower = {}
    for raw_name, raw_data in entries.items():
        name = normalize_relpath(raw_name)
        if not isinstance(raw_data, (bytes, bytearray)):
            raise PackagingError("Zip entry data must be bytes: {}".format(name))
        lower = name.lower()
        if lower in seen_lower:
            raise PackagingError(
                "Duplicate zip path (case-insensitive): {} / {}".format(
                    seen_lower[lower], name
                )
            )
        seen_lower[lower] = name
        normalized[name] = bytes(raw_data)
    buffer = io.BytesIO()
    with zipfile.ZipFile(
        buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
    ) as archive:
        for name in sorted(normalized):
            data = normalized[name]
            info = zipfile.ZipInfo(filename=name, date_time=FIXED_ZIP_DATETIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            info.flag_bits = 0
            info.extra = b""
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    return buffer.getvalue()


def read_zip_entries(data, max_files=MAX_ZIP_FILES, max_total_bytes=MAX_ZIP_TOTAL_BYTES):
    """Read all regular entries from zip bytes, rejecting unsafe paths/sizes."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise PackagingError("Zip data is empty or not bytes")
    try:
        archive = zipfile.ZipFile(io.BytesIO(bytes(data)))
    except (zipfile.BadZipFile, OSError):
        raise PackagingError("Corrupt zip archive")
    with archive:
        infos = archive.infolist()
        files = [i for i in infos if not i.is_dir()]
        if not files:
            raise PackagingError("Zip archive is empty")
        if len(files) > max_files:
            raise PackagingError("Zip archive has too many files")
        if sum(int(i.file_size or 0) for i in files) > max_total_bytes:
            raise PackagingError("Zip archive uncompressed size exceeds limit")
        entries = {}
        seen_lower = {}
        for info in files:
            if info.flag_bits & 0x1:
                raise PackagingError("Encrypted zip entries are not supported")
            name = normalize_relpath(info.filename.replace("\\", "/"))
            if name == MANIFEST_NAME or name.endswith("/" + MANIFEST_NAME) or name:
                pass
            lower = name.lower()
            if lower in seen_lower:
                raise PackagingError(
                    "Duplicate zip entry: {} / {}".format(seen_lower[lower], name)
                )
            seen_lower[lower] = name
            try:
                payload = archive.read(info)
            except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
                raise PackagingError("Could not read zip entry {}: {}".format(name, exc))
            if len(payload) != int(info.file_size):
                raise PackagingError("Zip entry size mismatch: {}".format(name))
            entries[name] = payload
    return entries


def _parse_annotation(data, path):
    if len(data) > MAX_JSON_BYTES:
        raise PackagingError("Annotation JSON is too large: {}".format(path))
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise PackagingError("Invalid annotation JSON {}: {}".format(path, exc))
    if not isinstance(parsed, dict):
        raise PackagingError("Annotation JSON {} must be an object".format(path))
    if "shapes" not in parsed or not isinstance(parsed.get("shapes"), list):
        raise PackagingError("Annotation JSON {} must contain a shapes list".format(path))
    image_path = parsed.get("imagePath")
    if not isinstance(image_path, str) or not image_path.strip():
        raise PackagingError("Annotation JSON {} must contain imagePath".format(path))
    return parsed


def _resolve_image_relpath(json_relpath, image_path):
    image_path = image_path.strip().replace("\\", "/")
    if _DRIVE_RE.match(image_path) or image_path.startswith("/"):
        raise PackagingError(
            "imagePath in {} must be relative: {}".format(json_relpath, image_path)
        )
    parent = PurePosixPath(json_relpath).parent.as_posix()
    joined = posixpath.normpath(posixpath.join(parent, image_path))
    return normalize_relpath(joined)


def build_dataset_package(file_entries, dataset_name, metadata=None):
    """Canonicalize in-memory files into a deterministic dataset zip.

    ``file_entries`` maps relative folder paths to bytes.  Image files and
    labelme annotation JSONs are required; other files are rejected so the
    archive layout stays canonical.  Annotation ``imagePath`` values are
    rewritten to the relative path within the dataset folder.
    """
    if not isinstance(file_entries, dict):
        raise PackagingError("Dataset files must be a mapping")
    dataset_name = (dataset_name or "").strip()
    if not dataset_name:
        raise PackagingError("dataset_name is required")
    if len(dataset_name) > 255:
        raise PackagingError("dataset_name is too long")
    slug = safe_slug(dataset_name)
    normalized = {}
    for raw_path, raw_data in file_entries.items():
        rel = normalize_relpath(raw_path)
        if rel == MANIFEST_NAME:
            raise PackagingError("Do not include a top-level manifest.json")
        if not isinstance(raw_data, (bytes, bytearray)):
            raise PackagingError("Dataset file data must be bytes: {}".format(rel))
        normalized[rel] = bytes(raw_data)

    images = {}
    annotations = {}
    for rel in sorted(normalized):
        data = normalized[rel]
        if is_image_name(rel):
            images[rel] = data
        elif rel.lower().endswith(".json"):
            annotations[rel] = _parse_annotation(data, rel)
        else:
            raise PackagingError(
                "Unsupported dataset file (images and labelme .json only): {}".format(rel)
            )
    if not images:
        raise PackagingError("Dataset contains no image files")
    if not annotations:
        raise PackagingError("Dataset contains no labelme annotation JSON files")

    entries = {}
    files_manifest = []
    for rel in sorted(images):
        arc = "{}/{}".format(slug, rel)
        data = images[rel]
        entries[arc] = data
        files_manifest.append(
            {
                "path": rel,
                "archive_path": arc,
                "kind": "image",
                "size": len(data),
                "sha256": sha256_bytes(data),
            }
        )
    for rel in sorted(annotations):
        parsed = annotations[rel]
        image_rel = _resolve_image_relpath(rel, parsed.get("imagePath"))
        if image_rel not in images:
            raise PackagingError(
                "Annotation {} references missing image '{}'".format(
                    rel, parsed.get("imagePath")
                )
            )
        parent = PurePosixPath(rel).parent.as_posix()
        rewritten = posixpath.relpath(image_rel, parent if parent != "." else ".")
        if rewritten == ".":
            rewritten = PurePosixPath(image_rel).name
        parsed = dict(parsed)
        parsed["imagePath"] = rewritten
        data = _json_bytes(parsed)
        arc = "{}/{}".format(slug, rel)
        entries[arc] = data
        files_manifest.append(
            {
                "path": rel,
                "archive_path": arc,
                "kind": "annotation",
                "size": len(data),
                "sha256": sha256_bytes(data),
            }
        )
    manifest = {
        "format": DATASET_FORMAT,
        "dataset_name": dataset_name,
        "dataset_slug": slug,
        "folder": slug,
        "image_count": len(images),
        "annotation_count": len(annotations),
        "file_count": len(images) + len(annotations),
        "metadata": metadata if isinstance(metadata, dict) else {},
        "files": files_manifest,
    }
    entries[MANIFEST_NAME] = _json_bytes(manifest, pretty=True)
    return deterministic_zip_bytes(entries)


def pack_dataset_folder(folder, dataset_name, metadata=None, max_file_bytes=None):
    """Package a local folder (images + labelme JSONs) into canonical bytes."""
    folder = Path(folder)
    if not folder.is_dir():
        raise PackagingError("Dataset folder not found: {}".format(folder))
    file_entries = {}
    for path in sorted(folder.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(folder).as_posix()
        parts = rel.split("/")
        if any(part in _IGNORED_DIRS for part in parts[:-1]):
            continue
        if rel == MANIFEST_NAME or path.name.startswith("."):
            continue
        if any(part.startswith(".") for part in parts):
            continue
        rel = normalize_relpath(rel)
        data = path.read_bytes()
        if max_file_bytes is not None and len(data) > int(max_file_bytes):
            raise PackagingError("File too large to package: {}".format(rel))
        file_entries[rel] = data
    return build_dataset_package(file_entries, dataset_name, metadata=metadata)


def inspect_package(data):
    """Validate a canonical dataset zip and return its parsed summary."""
    entries = read_zip_entries(data)
    manifest_raw = entries.get(MANIFEST_NAME)
    if manifest_raw is None:
        raise PackagingError("manifest.json is missing from package root")
    try:
        manifest = json.loads(manifest_raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise PackagingError("manifest.json is not valid UTF-8 JSON")
    if not isinstance(manifest, dict) or manifest.get("format") != DATASET_FORMAT:
        raise PackagingError("Unsupported dataset package format")
    dataset_name = manifest.get("dataset_name")
    slug = manifest.get("dataset_slug")
    if not isinstance(dataset_name, str) or not dataset_name.strip():
        raise PackagingError("manifest dataset_name is missing")
    if not isinstance(slug, str) or safe_slug(slug) != slug or slug != slug.strip():
        raise PackagingError("manifest dataset_slug is invalid")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise PackagingError("manifest files list is missing or empty")

    expected_paths = set()
    image_paths = set()
    annotation_paths = set()
    for item in files:
        if not isinstance(item, dict):
            raise PackagingError("manifest file entry is invalid")
        rel = normalize_relpath(item.get("path"))
        arc = normalize_relpath(item.get("archive_path"))
        if arc != "{}/{}".format(slug, rel):
            raise PackagingError("manifest archive_path does not match dataset folder")
        if rel in expected_paths:
            raise PackagingError("Duplicate manifest file path: {}".format(rel))
        expected_paths.add(rel)
        payload = entries.get(arc)
        if payload is None:
            raise PackagingError("Package is missing declared file: {}".format(arc))
        if len(payload) != int(item.get("size", -1)):
            raise PackagingError("Package size mismatch for {}".format(arc))
        if sha256_bytes(payload) != item.get("sha256"):
            raise PackagingError("Package sha256 mismatch for {}".format(arc))
        kind = item.get("kind")
        if kind == "image" and is_image_name(rel):
            image_paths.add(rel)
        elif kind == "annotation" and rel.lower().endswith(".json"):
            parsed = _parse_annotation(payload, arc)
            resolved = _resolve_image_relpath(rel, parsed.get("imagePath"))
            if resolved not in {
                f["path"] for f in files if f.get("kind") == "image"
            }:
                raise PackagingError(
                    "Annotation {} references a missing image".format(rel)
                )
            annotation_paths.add(rel)
        else:
            raise PackagingError("Unsupported declared file kind/path: {} ({})".format(rel, kind))

    actual_extra = set(entries) - expected_paths - set(
        "{}/{}".format(slug, rel) for rel in expected_paths
    ) - {MANIFEST_NAME}
    if actual_extra:
        raise PackagingError("Package contains undeclared entries")
    actual_arcs = {a for a in entries if a != MANIFEST_NAME}
    declared_arcs = {"{}/{}".format(slug, rel) for rel in expected_paths}
    if actual_arcs != declared_arcs:
        raise PackagingError("Package entries do not match manifest")
    if not image_paths or not annotation_paths:
        raise PackagingError("Package must contain images and labelme annotations")
    if int(manifest.get("image_count", -1)) != len(image_paths):
        raise PackagingError("manifest image_count mismatch")
    if int(manifest.get("annotation_count", -1)) != len(annotation_paths):
        raise PackagingError("manifest annotation_count mismatch")
    if int(manifest.get("file_count", -1)) != len(expected_paths):
        raise PackagingError("manifest file_count mismatch")
    return {
        "format": DATASET_FORMAT,
        "dataset_name": dataset_name,
        "dataset_slug": slug,
        "folder": slug,
        "manifest": manifest,
        "metadata": manifest.get("metadata") if isinstance(manifest.get("metadata"), dict) else {},
        "files": files,
        "file_count": len(expected_paths),
        "image_count": len(image_paths),
        "annotation_count": len(annotation_paths),
        "size": len(data),
        "sha256": sha256_bytes(data),
    }


def split_bytes(data, max_part_bytes=DEFAULT_MAX_PART_BYTES):
    """Split bytes into deterministic ordered upload parts."""
    if not isinstance(data, (bytes, bytearray)):
        raise PackagingError("Package data must be bytes")
    data = bytes(data)
    if not data:
        raise PackagingError("Cannot split empty package")
    max_part_bytes = int(max_part_bytes)
    if max_part_bytes < 1:
        raise PackagingError("max_part_bytes must be >= 1")
    if max_part_bytes > 100 * 1024 * 1024:
        raise PackagingError("max_part_bytes is too large (max 100 MiB)")
    parts = []
    for index, offset in enumerate(range(0, len(data), max_part_bytes), start=1):
        chunk = data[offset : offset + max_part_bytes]
        parts.append(
            {
                "part_number": index,
                "data": chunk,
                "size": len(chunk),
                "sha256": sha256_bytes(chunk),
            }
        )
    if len(parts) > 10000:
        raise PackagingError("Package requires too many upload parts")
    return parts


def merge_bytes(parts, expected_sha256=None, expected_size=None):
    """Concatenate ordered part bytes and optionally verify the whole hash."""
    parts = list(parts)
    if not parts:
        raise PackagingError("No upload parts to merge")
    merged = bytearray()
    for part in parts:
        if not isinstance(part, (bytes, bytearray)):
            raise PackagingError("Part data must be bytes")
        merged.extend(part)
    data = bytes(merged)
    if not data:
        raise PackagingError("Merged package is empty")
    if expected_size is not None and len(data) != int(expected_size):
        raise PackagingError(
            "Merged size {} does not match expected {}".format(
                len(data), int(expected_size)
            )
        )
    if expected_sha256 is not None and sha256_bytes(data) != expected_sha256:
        raise PackagingError("Merged package sha256 does not match expected value")
    return data


def merge_review_packages(labelled_packages, metadata=None):
    """Merge canonical packages side-by-side into one deterministic review zip.

    ``labelled_packages`` is an iterable of ``(folder_label, zip_bytes)``.
    Each package lands under ``<folder_label>/`` (including its root manifest
    and dataset folder).  Duplicate labels get a numeric suffix.
    """
    packages = list(labelled_packages or [])
    if not packages:
        raise PackagingError("Select at least one package to merge")
    used = set()
    entries = {}
    folders = []
    for raw_label, raw_data in packages:
        summary = inspect_package(raw_data)
        base_label = safe_folder_label(raw_label)
        label = base_label
        suffix = 2
        while label.lower() in used:
            label = "{}_{}".format(base_label, suffix)[:120]
            suffix += 1
        used.add(label.lower())
        package_entries = read_zip_entries(raw_data)
        for rel, data in package_entries.items():
            arc = "{}/{}".format(label, rel)
            if arc in entries:
                raise PackagingError("Duplicate merged entry: {}".format(arc))
            entries[arc] = data
        folders.append(
            {
                "folder": label,
                "dataset_name": summary["dataset_name"],
                "dataset_slug": summary["dataset_slug"],
                "file_count": summary["file_count"],
                "image_count": summary["image_count"],
                "annotation_count": summary["annotation_count"],
            }
        )
    manifest = {
        "format": MERGED_FORMAT,
        "metadata": metadata if isinstance(metadata, dict) else {},
        "folders": folders,
        "files": sorted(entries),
    }
    entries[MANIFEST_NAME] = _json_bytes(manifest, pretty=True)
    return deterministic_zip_bytes(entries)


def part_key(batch_id, part_number):
    """Deterministic storage key fragment for a batch part."""
    return "batch_{}/parts/part_{:05d}.part".format(int(batch_id), int(part_number))
