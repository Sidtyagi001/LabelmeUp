import cv2
import boto3
from moto import mock_aws

from scripts.seed_videos import generate_clip, seed_bucket


def test_generate_clip_is_readable_video(tmp_path):
    path = generate_clip(tmp_path / "clip.mp4", index=1, frames=8)
    assert path.is_file() and path.stat().st_size > 100
    cap = cv2.VideoCapture(str(path))
    try:
        assert cap.isOpened()
        count = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            count += 1
            assert frame is not None and frame.shape[0] > 0
        assert count == 8
    finally:
        cap.release()


@mock_aws
def test_seed_uploads_six_videos_and_links(tmp_path):
    s3 = boto3.client(
        "s3",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )
    bucket = "source-videos"
    s3.create_bucket(Bucket=bucket)
    out_dir = tmp_path / "output"
    links_path = tmp_path / "links.txt"
    result = seed_bucket(
        s3, out_dir=out_dir, links_path=links_path, bucket=bucket, count=6, frames=6
    )
    assert len(result["keys"]) == 6
    contents = s3.list_objects_v2(Bucket=bucket).get("Contents", [])
    assert sorted(c["Key"] for c in contents) == sorted(result["keys"])
    assert all(c["Size"] > 100 for c in contents)
    lines = links_path.read_text(encoding="utf-8").splitlines()
    assert lines == [
        "s3://source-videos/seed/seed_{:03d}.mp4".format(i) for i in range(1, 7)
    ]
    assert (out_dir / "seed_001.mp4").is_file()
    # each clip opens in OpenCV with the requested frames
    for i in range(1, 7):
        cap = cv2.VideoCapture(str(out_dir / "seed_{:03d}.mp4".format(i)))
        try:
            assert cap.isOpened()
        finally:
            cap.release()
