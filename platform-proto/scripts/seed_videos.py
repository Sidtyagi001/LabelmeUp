"""Generate 6 tiny sample MP4s with OpenCV, upload them to source-videos and
write the matching links .txt for the Admin panel link importer.

Run from platform-proto/:
    .venv\\Scripts\\python.exe scripts\\seed_videos.py
"""
import os
import sys
import zipfile
from pathlib import Path

import cv2
import numpy as np

try:
    from envload import load_env
    from init_buckets import client, BUCKETS
except ImportError:  # imported as a module in tests
    from scripts.envload import load_env
    from scripts.init_buckets import client, BUCKETS

load_env()

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "seed" / "output"
DEFAULT_LINKS = ROOT / "seed" / "links.txt"
WIDTH, HEIGHT = 320, 240
FPS = 10
FRAMES = 25


def generate_clip(path, index=0, width=WIDTH, height=HEIGHT, fps=FPS, frames=FRAMES):
    """Write a small MP4 with a moving colored shape on a plain background."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    palette = [
        (60, 120, 230),
        (80, 200, 120),
        (230, 140, 60),
        (200, 80, 200),
        (60, 200, 230),
        (220, 200, 70),
    ]
    color = palette[index % len(palette)]
    bg = (32, 38, 48)
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*"mp4v"), float(fps), (width, height)
    )
    if not writer.isOpened():
        raise RuntimeError("OpenCV could not open VideoWriter for {}".format(path))
    try:
        for frame_index in range(frames):
            frame = np.full((height, width, 3), bg, dtype=np.uint8)
            # moving object
            x = int(40 + (width - 120) * frame_index / max(1, frames - 1))
            y = int(height / 2 + 40 * np.sin(frame_index / 3.0))
            kind = index % 3
            if kind == 0:
                cv2.circle(frame, (x, y), 26, color, -1)
            elif kind == 1:
                cv2.rectangle(frame, (x - 26, y - 22), (x + 26, y + 22), color, -1)
            else:
                pts = np.array(
                    [[x, y - 28], [x - 28, y + 24], [x + 28, y + 24]],
                    dtype=np.int32,
                )
                cv2.fillPoly(frame, [pts], color)
            # static corner marker + frame number for visual variety
            cv2.rectangle(frame, (8, 8), (34, 24), (220, 220, 220), -1)
            cv2.putText(
                frame,
                "{}:{}".format(index + 1, frame_index),
                (10, 21),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                (20, 20, 20),
                1,
                cv2.LINE_AA,
            )
            writer.write(frame)
    finally:
        writer.release()
    return path


def generate_sample_image(path, index=0, width=320, height=240):
    """Write a small PNG/JPG sample image for the image/zip intake demo."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    palette = [(230, 120, 60), (80, 200, 120), (60, 140, 230)]
    frame = np.full((height, width, 3), (36, 42, 52), dtype=np.uint8)
    color = palette[index % len(palette)]
    cv2.circle(frame, (width // 2, height // 2), 48, color, -1)
    cv2.rectangle(frame, (14, 14), (86, 42), (220, 220, 220), -1)
    cv2.putText(
        frame,
        "sample {}".format(index + 1),
        (22, 34),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.5,
        (20, 20, 20),
        1,
        cv2.LINE_AA,
    )
    cv2.imwrite(str(path), frame)
    return path


def seed_bucket(
    s3,
    out_dir=DEFAULT_OUT,
    links_path=DEFAULT_LINKS,
    bucket=None,
    count=6,
    frames=FRAMES,
    include_extras=False,
):
    """Generate ``count`` clips, upload to ``bucket``, write ``links_path``.

    With ``include_extras=True`` also uploads one sample image and a zip of
    sample images (used by the demo/reset script); the default stays the
    legacy six-video seed used by the phase-2 tests.
    """
    bucket = bucket or os.getenv("SOURCE_BUCKET", "source-videos")
    out_dir = Path(out_dir)
    links_path = Path(links_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    links_path.parent.mkdir(parents=True, exist_ok=True)
    links = []
    keys = []
    for index in range(count):
        filename = "seed_{:03d}.mp4".format(index + 1)
        path = generate_clip(out_dir / filename, index=index, frames=frames)
        key = "seed/" + filename
        s3.put_object(
            Bucket=bucket,
            Key=key,
            Body=path.read_bytes(),
            ContentType="video/mp4",
        )
        keys.append(key)
        links.append("s3://{}/{}".format(bucket, key))
    if include_extras:
        # 1) a single sample image
        image_path = generate_sample_image(out_dir / "sample_image.png", index=0)
        image_key = "seed/sample_image.png"
        s3.put_object(
            Bucket=bucket,
            Key=image_key,
            Body=image_path.read_bytes(),
            ContentType="image/png",
        )
        keys.append(image_key)
        links.append("s3://{}/{}".format(bucket, image_key))
        # 2) a zip containing several sample images
        zip_members = []
        for index in range(3):
            member_name = "images/sample_{:02d}.jpg".format(index + 1)
            member_path = out_dir / "zip_images" / member_name
            generate_sample_image(member_path, index=index + 1)
            zip_members.append((member_name, member_path))
        zip_path = out_dir / "sample_images.zip"
        with zipfile.ZipFile(
            str(zip_path), "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            for member_name, member_path in zip_members:
                archive.write(str(member_path), arcname=member_name)
        zip_key = "seed/sample_images.zip"
        s3.put_object(
            Bucket=bucket,
            Key=zip_key,
            Body=zip_path.read_bytes(),
            ContentType="application/zip",
        )
        keys.append(zip_key)
        links.append("s3://{}/{}".format(bucket, zip_key))
    links_path.write_text("\n".join(links) + "\n", encoding="utf-8")
    return {"bucket": bucket, "keys": keys, "links": links, "links_path": links_path}


def main():
    s3 = client()
    source_bucket = os.getenv("SOURCE_BUCKET", "source-videos")
    try:
        existing = {b["Name"] for b in s3.list_buckets().get("Buckets", [])}
    except Exception as exc:
        print("Could not reach S3 at {}: {}".format(os.getenv("S3_ENDPOINT"), exc))
        return 1
    for bucket in BUCKETS:
        if bucket not in existing:
            s3.create_bucket(Bucket=bucket)
    result = seed_bucket(s3, bucket=source_bucket, include_extras=True)
    print(
        "Seeded {} sample items (videos + image + image zip) into bucket '{}':".format(
            len(result["keys"]), result["bucket"]
        )
    )
    for key in result["keys"]:
        print("  uploaded s3://{}/{}".format(result["bucket"], key))
    print("Links file: {}".format(result["links_path"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
