"""
KIRI Engine Photo Scan: build a 3D model from photos or from a video.

Flow:
  • Images (20–300): upload directly to KIRI Photo Scan.
  • Video: sample evenly spaced frames (different times = viewpoints), then same API.
  • Result: poll status -> download ZIP containing your 3D export (e.g. GLB) for viewing in any glTF viewer.

Requires: pip install requests
Video input: pip install opencv-python-headless (used by web_server and CLI --video)
Set API_KEY in this file or environment variable KIRI_API_KEY (see _api_key()).

Web UI (video or images): run web_server.py, open http://127.0.0.1:5000
  Use “Or upload one video”, set frame count, Upload & start scan, then download ZIP and open the GLB.

CLI: python kiri_photo_scan.py img1.jpg ...  OR  put images in ./photos/
     python kiri_photo_scan.py --video clip.mp4 --frames 60

MIN_IMAGES / MAX_IMAGES match KIRI's Photo Scan API (20–300 images). Fewer images often return HTTP 500 from their servers.
"""

from __future__ import annotations

import argparse
import re
import os
import shutil
import sys
import time
import mimetypes
import pathlib
import tempfile

import requests

try:
    import cv2  # type: ignore
except ImportError:
    cv2 = None

BASE = "https://api.kiriengine.app/api/v1/open"

# KIRI Photo Scan API requires 20–300 images (see docs.kiriengine.app). Do not lower this.
MIN_IMAGES = 20
MAX_IMAGES = 300

# Optional: paste key here. Safer: set OS env KIRI_API_KEY and leave this empty.
API_KEY = "kiri_7bhmh7aZEWUt-rubdRQjzTh5WFGO-B-XumWhJRdyIdI"

# getStatus: -1 Uploading, 0 Processing, 1 Failed, 2 Successful, 3 Queuing, 4 Expired
STATUS_SUCCESS = 2


def _api_key() -> str:
    return (API_KEY or os.environ.get("KIRI_API_KEY", "")).strip()


def api_key_configured() -> bool:
    """True if API_KEY or KIRI_API_KEY is set (used by web_server.py)."""
    return bool(_api_key())


def _headers() -> dict[str, str]:
    key = _api_key()
    if not key:
        sys.exit(
            "Set API_KEY at the top of kiri_photo_scan.py or set KIRI_API_KEY in the environment."
        )
    return {"Authorization": f"Bearer {key}"}


def _guess_mime(path: pathlib.Path) -> str:
    mime, _ = mimetypes.guess_type(str(path))
    return mime or "application/octet-stream"


def _parse_kiri_response(r: requests.Response) -> dict:
    """Turn KIRI HTTP responses into JSON; on error include body in the exception."""
    try:
        body = r.json()
    except Exception:
        snippet = (r.text or "")[:1200]
        raise RuntimeError(
            f"KIRI HTTP {r.status_code} (not JSON). First bytes: {snippet!r}"
        ) from None
    if not r.ok:
        raise RuntimeError(f"KIRI HTTP {r.status_code}: {body}")
    return body


def _kiri_data(body: dict) -> dict:
    """Successful JSON envelope (`ok` + `data` object). API may use code 0 or 200."""
    if not body.get("ok"):
        raise RuntimeError(f"KIRI error: {body}")
    data = body.get("data")
    if not isinstance(data, dict):
        raise RuntimeError(f"KIRI error: {body}")
    return data


def upload_photo_scan_streams(
    named_streams: list[tuple[str, object]],
    *,
    model_quality: int = 0,
    texture_quality: int = 0,
    file_format: str = "GLB",
    is_mask: int = 0,
    texture_smoothing: int = 0,
) -> str:
    """
    POST /photo/image from open streams. Each item is (filename, binary file-like).

    model_quality: 0 High, 1 Medium, 2 Low, 3 Ultra
    texture_quality: 0 4K, 1 2K, 2 1K, 3 8K
    file_format: obj, fbx, stl, ply, glb, gltf, usdz, xyz
    """
    if not named_streams:
        raise ValueError("No images provided")

    url = f"{BASE}/photo/image"
    files: list[tuple[str, tuple[str, object, str]]] = []
    for name, fh in named_streams:
        mime = _guess_mime(pathlib.Path(name))
        files.append(("imagesFiles", (name, fh, mime)))

    data = {
        "modelQuality": str(model_quality),
        "textureQuality": str(texture_quality),
        "fileFormat": file_format,
        "isMask": str(is_mask),
        "textureSmoothing": str(texture_smoothing),
    }
    r = requests.post(url, headers=_headers(), files=files, data=data, timeout=600)
    body = _parse_kiri_response(r)
    data = _kiri_data(body)
    if not data.get("serialize"):
        raise RuntimeError(f"Upload failed: {body}")
    return str(data["serialize"])


def upload_photo_scan(
    image_paths: list[str | pathlib.Path],
    *,
    model_quality: int = 0,
    texture_quality: int = 0,
    file_format: str = "GLB",
    is_mask: int = 0,
    texture_smoothing: int = 0,
) -> str:
    """POST /photo/image from paths on disk."""
    paths = [pathlib.Path(p).resolve() for p in image_paths]
    for p in paths:
        if not p.is_file():
            raise FileNotFoundError(p)

    handles: list[object] = []
    try:
        streams: list[tuple[str, object]] = []
        for p in paths:
            fh = open(p, "rb")
            handles.append(fh)
            streams.append((p.name, fh))
        return upload_photo_scan_streams(
            streams,
            model_quality=model_quality,
            texture_quality=texture_quality,
            file_format=file_format,
            is_mask=is_mask,
            texture_smoothing=texture_smoothing,
        )
    finally:
        for h in handles:
            h.close()


def get_status(serialize: str) -> int:
    r = requests.get(
        f"{BASE}/model/getStatus",
        headers=_headers(),
        params={"serialize": serialize},
        timeout=120,
    )
    body = _parse_kiri_response(r)
    data = _kiri_data(body)
    if "status" not in data:
        raise RuntimeError(f"getStatus failed: {body}")
    return int(data["status"])


def get_model_zip_url(serialize: str) -> str:
    r = requests.get(
        f"{BASE}/model/getModelZip",
        headers=_headers(),
        params={"serialize": serialize},
        timeout=120,
    )
    body = _parse_kiri_response(r)
    data = _kiri_data(body)
    url = data.get("modelUrl")
    if not url:
        raise RuntimeError(f"getModelZip failed: {body}")
    return str(url)


def wait_and_download(
    serialize: str,
    out_zip: str | pathlib.Path,
    *,
    poll_seconds: float = 10.0,
) -> pathlib.Path:
    out = pathlib.Path(out_zip)
    while True:
        st = get_status(serialize)
        print(f"serialize={serialize} status={st}")
        if st == STATUS_SUCCESS:
            break
        if st == 1:
            raise RuntimeError("Processing failed (status=1)")
        if st == 4:
            raise RuntimeError("Job expired (status=4)")
        time.sleep(poll_seconds)

    url = get_model_zip_url(serialize)
    r = requests.get(url, timeout=600)
    r.raise_for_status()
    out.write_bytes(r.content)
    print(f"Saved: {out.resolve()}")
    return out


def _images_in_folder(folder: pathlib.Path) -> list[pathlib.Path]:
    allowed = {".jpg", ".jpeg", ".png", ".webp"}
    if not folder.is_dir():
        return []
    out = [
        p
        for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in allowed
    ]
    return sorted(out, key=lambda x: x.name.lower())


def clamp_frame_count(n: int) -> int:
    return max(MIN_IMAGES, min(int(n), MAX_IMAGES))


def _even_frame_indices(total_frames: int, want: int) -> list[int]:
    """Spread `want` indices across [0, total_frames - 1] (inclusive)."""
    if total_frames <= 0:
        return []
    want = min(want, total_frames)
    if want == 1:
        return [0]
    return [int(round(i * (total_frames - 1) / (want - 1))) for i in range(want)]


def _count_video_frames(cap: "cv2.VideoCapture") -> int:
    """Frame count via CAP_PROP_FRAME_COUNT, or by grabbing if unknown."""
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if n > 0:
        return n
    count = 0
    while True:
        ok = cap.grab()
        if not ok:
            break
        count += 1
    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
    return count


def extract_frames_from_video(
    video_path: str | pathlib.Path,
    out_dir: str | pathlib.Path | None = None,
    *,
    num_frames: int = 60,
) -> list[pathlib.Path]:
    """
    Sample evenly spaced frames from a video (different times = different viewpoints
    when the camera or subject moves). Writes JPEGs and returns their paths.

    num_frames is clamped to MIN_IMAGES..MAX_IMAGES and to the video's frame count.
    """
    if cv2 is None:
        raise RuntimeError(
            "Video support requires OpenCV: pip install opencv-python-headless"
        )
    vp = pathlib.Path(video_path).resolve()
    if not vp.is_file():
        raise FileNotFoundError(vp)

    num_frames = clamp_frame_count(num_frames)
    tmp_own = out_dir is None
    out = pathlib.Path(out_dir) if out_dir is not None else pathlib.Path(
        tempfile.mkdtemp(prefix="kiri_video_frames_")
    )
    out.mkdir(parents=True, exist_ok=True)

    cap = cv2.VideoCapture(str(vp))
    if not cap.isOpened():
        if tmp_own:
            shutil.rmtree(out, ignore_errors=True)
        raise RuntimeError(f"Could not open video: {vp}")

    try:
        total = _count_video_frames(cap)
        if total < MIN_IMAGES:
            raise RuntimeError(
                f"Video has only {total} frame(s); need at least {MIN_IMAGES} for KIRI."
            )
        take = min(num_frames, total)
        indices = _even_frame_indices(total, take)
        paths: list[pathlib.Path] = []
        for i, idx in enumerate(indices):
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                raise RuntimeError(
                    f"Could not decode frame {idx} "
                    "(try re-encoding the video as H.264 in an MP4 container)."
                )
            dest = out / f"frame_{i:05d}.jpg"
            cv2.imwrite(
                str(dest),
                frame,
                [cv2.IMWRITE_JPEG_QUALITY, 92],
            )
            paths.append(dest)
        return paths
    finally:
        cap.release()


def upload_photo_scan_from_video(
    video_path: str | pathlib.Path,
    *,
    num_frames: int = 60,
    model_quality: int = 0,
    texture_quality: int = 0,
    file_format: str = "GLB",
    is_mask: int = 0,
    texture_smoothing: int = 0,
) -> tuple[str, list[pathlib.Path]]:
    """
    Video input path: extract frames, upload to KIRI Photo Scan, get a job id for the 3D model.

    Returns (serialize, frame_paths). After upload succeeds, delete frame_paths[0].parent to free disk.
    """
    paths = extract_frames_from_video(video_path, None, num_frames=num_frames)
    tmp_root = paths[0].parent
    try:
        ser = upload_photo_scan(
            paths,
            model_quality=model_quality,
            texture_quality=texture_quality,
            file_format=file_format,
            is_mask=is_mask,
            texture_smoothing=texture_smoothing,
        )
        return ser, paths
    except Exception:
        shutil.rmtree(tmp_root, ignore_errors=True)
        raise


def _clean_video_positionals(
    paths: list[pathlib.Path],
) -> tuple[list[pathlib.Path], int | None]:
    """
    Drop mistaken "optional" syntax copied from help text.

    Users often type literal `[` `]` around `--frames N`. On PowerShell, `[--frames 60]`
    becomes two argv tokens `[--frames` and `60]`, which argparse treats as image paths.
    """
    override_frames: int | None = None
    out: list[pathlib.Path] = []
    for p in paths:
        name = p.name
        if name in ("[", "]"):
            continue
        if name.startswith("[--frames"):
            continue
        m = re.fullmatch(r"(\d+)\]", name)
        if m:
            override_frames = int(m.group(1))
            continue
        out.append(p)
    return out, override_frames


def main() -> None:
    if len(sys.argv) < 2:
        folder = pathlib.Path("photos")
        folder.mkdir(parents=True, exist_ok=True)

        print(
            "Browser upload (what you use in the web UI):\n"
            "  Run:  python web_server.py\n"
            "  Open: http://127.0.0.1:5000\n"
            "  Images are sent from the browser - you do NOT need files in .\\photos\\ for that.\n"
            "  You can upload a video there; the server extracts frames for KIRI.\n\n"
            "CLI-only (scan from disk without the web UI):\n"
            f"  - Put at least {MIN_IMAGES} images (.jpg .png .webp) in:\n"
            f"      {folder.resolve()}\n"
            "    then run this command again with no arguments, OR\n"
            "  - Pass paths: python kiri_photo_scan.py img1.jpg img2.jpg ...\n"
            "  - Or video: python kiri_photo_scan.py --video clip.mp4 --frames 60\n"
            "    (do not type square brackets; on PowerShell they break --frames.)\n\n"
            "Configure API key in kiri_photo_scan.py (API_KEY) or set KIRI_API_KEY.\n"
        )

        candidates = _images_in_folder(folder)
        n = len(candidates)
        if n < MIN_IMAGES:
            need = MIN_IMAGES - n
            print(
                f"CLI folder mode: found {n} image(s) in photos\\ - add {need} more to reach "
                f"the minimum of {MIN_IMAGES} for a command-line run.\n"
                "(Ignore this if you only use the web UI; nothing is wrong.)"
            )
            sys.exit(0)

        print(f"CLI folder mode: uploading {n} image(s) from photos\\ ...")
        ser = upload_photo_scan(candidates)
        print("serialize:", ser)
        wait_and_download(ser, "kiri_model.zip")
        return

    parser = argparse.ArgumentParser(description="KIRI Photo Scan CLI")
    parser.add_argument(
        "--video",
        type=pathlib.Path,
        default=None,
        metavar="PATH",
        help="Video file: extract evenly spaced frames, then upload to KIRI",
    )
    parser.add_argument(
        "--frames",
        type=int,
        default=60,
        metavar="N",
        help=f"Number of frames to extract from video ({MIN_IMAGES}-{MAX_IMAGES}, default 60)",
    )
    parser.add_argument(
        "images",
        nargs="*",
        type=pathlib.Path,
        help="Image files (20–300)",
    )
    args = parser.parse_args()

    if args.video is not None:
        cleaned, frame_override = _clean_video_positionals(list(args.images))
        if frame_override is not None:
            args.frames = frame_override
        args.images = cleaned
        if args.images:
            print("Error: use either --video or image paths, not both.", file=sys.stderr)
            sys.exit(1)
        if not args.video.is_file():
            print(f"Error: not a file: {args.video}", file=sys.stderr)
            sys.exit(1)
        nf = clamp_frame_count(args.frames)
        print(f"Extracting {nf} frame(s) from {args.video.name} ...")
        ser, paths = upload_photo_scan_from_video(
            args.video,
            num_frames=nf,
        )
        try:
            print("serialize:", ser)
            wait_and_download(ser, "kiri_model.zip")
        finally:
            shutil.rmtree(paths[0].parent, ignore_errors=True)
        return

    if not args.images:
        parser.error("Provide image paths or --video PATH")

    if len(args.images) < MIN_IMAGES:
        print(
            f"Error: need at least {MIN_IMAGES} images; got {len(args.images)}.",
            file=sys.stderr,
        )
        sys.exit(1)
    ser = upload_photo_scan(args.images)
    print("serialize:", ser)
    wait_and_download(ser, "kiri_model.zip")


if __name__ == "__main__":
    main()
