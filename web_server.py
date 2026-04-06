"""
Local web UI for KIRI Photo Scan.

- Serves frontend/ (HTML/CSS/JS)
- POST /api/scan  -> kiri_photo_scan.upload_photo_scan_streams (browser -> KIRI)
- POST /api/scan  with field "video" -> extract frames (OpenCV) then upload
- GET  /api/status, /api/zip-url -> poll + download link

Run from project root:  pip install flask requests opencv-python-headless
                         python web_server.py
Open: http://127.0.0.1:5000

Configure KIRI key in kiri_photo_scan.py (API_KEY) or set KIRI_API_KEY.
"""

from __future__ import annotations

import pathlib
import shutil
import tempfile

import requests
from flask import Flask, jsonify, request, send_from_directory
from werkzeug.utils import secure_filename

import kiri_photo_scan as kiri

ROOT = pathlib.Path(__file__).resolve().parent
FRONT = ROOT / "frontend"

app = Flask(__name__)
# Large multi-image uploads (adjust if needed)
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024

STATUS_LABELS: dict[int, str] = {
    -1: "Uploading",
    0: "Processing",
    1: "Failed",
    2: "Successful",
    3: "Queuing",
    4: "Expired",
}


@app.post("/api/scan")
def api_scan():
    video_fs = request.files.get("video")
    video_name = (video_fs.filename or "").strip() if video_fs else ""
    files = request.files.getlist("images")
    has_video = bool(video_fs and video_name)
    has_images = bool(files and any((f.filename or "").strip() for f in files))

    if has_video and has_images:
        return jsonify(
            {"ok": False, "error": "Send either a video or images, not both."}
        ), 400

    if not has_video and not has_images:
        return jsonify(
            {
                "ok": False,
                "error": "No files (use field name 'images' or 'video')",
            }
        ), 400

    model_quality = int(request.form.get("modelQuality", 0))
    texture_quality = int(request.form.get("textureQuality", 0))
    file_format = request.form.get("fileFormat", "GLB")
    is_mask = int(request.form.get("isMask", 0))
    texture_smoothing = int(request.form.get("textureSmoothing", 0))

    if has_video:
        tmp_root = pathlib.Path(tempfile.mkdtemp(prefix="kiri_video_upload_"))
        try:
            safe = secure_filename(video_name) or "upload.mp4"
            vpath = tmp_root / safe
            video_fs.save(vpath)
            frames_dir = tmp_root / "frames"
            fc = kiri.clamp_frame_count(int(request.form.get("frameCount", 60)))
            paths = kiri.extract_frames_from_video(
                vpath,
                frames_dir,
                num_frames=fc,
            )
            serialize = kiri.upload_photo_scan(
                paths,
                model_quality=model_quality,
                texture_quality=texture_quality,
                file_format=file_format,
                is_mask=is_mask,
                texture_smoothing=texture_smoothing,
            )
        except requests.RequestException as e:
            return jsonify({"ok": False, "error": f"KIRI request failed: {e}"}), 502
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)}), 500
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)

        return jsonify(
            {
                "ok": True,
                "serialize": serialize,
                "imageCount": len(paths),
                "frameCount": fc,
            }
        )

    streams: list[tuple[str, object]] = []
    for fs in files:
        if not fs.filename:
            continue
        try:
            fs.stream.seek(0)
        except OSError:
            pass
        streams.append((fs.filename, fs.stream))

    if not streams:
        return jsonify({"ok": False, "error": "No valid filenames"}), 400

    if len(streams) < kiri.MIN_IMAGES:
        return jsonify(
            {
                "ok": False,
                "error": f"Need at least {kiri.MIN_IMAGES} images; got {len(streams)}.",
            }
        ), 400

    try:
        serialize = kiri.upload_photo_scan_streams(
            streams,
            model_quality=model_quality,
            texture_quality=texture_quality,
            file_format=file_format,
            is_mask=is_mask,
            texture_smoothing=texture_smoothing,
        )
    except requests.RequestException as e:
        return jsonify({"ok": False, "error": f"KIRI request failed: {e}"}), 502
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

    return jsonify({"ok": True, "serialize": serialize, "imageCount": len(streams)})


@app.get("/api/status")
def api_status():
    serialize = request.args.get("serialize", "").strip()
    if not serialize:
        return jsonify({"ok": False, "error": "Missing serialize"}), 400
    try:
        status = kiri.get_status(serialize)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

    return jsonify(
        {
            "ok": True,
            "serialize": serialize,
            "status": status,
            "label": STATUS_LABELS.get(status, str(status)),
        }
    )


@app.get("/api/zip-url")
def api_zip_url():
    serialize = request.args.get("serialize", "").strip()
    if not serialize:
        return jsonify({"ok": False, "error": "Missing serialize"}), 400
    try:
        url = kiri.get_model_zip_url(serialize)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

    return jsonify({"ok": True, "serialize": serialize, "modelUrl": url})


@app.route("/")
def index():
    return send_from_directory(FRONT, "index.html")


@app.route("/<path:path>")
def frontend(path: str):
    if path.startswith("api"):
        return jsonify({"ok": False, "error": "Not found"}), 404
    return send_from_directory(FRONT, path)


if __name__ == "__main__":
    if not kiri.api_key_configured():
        raise SystemExit(
            "Configure KIRI: set API_KEY in kiri_photo_scan.py or set KIRI_API_KEY, then run again."
        )
    print(f"Serving UI from {FRONT}\n  http://127.0.0.1:5000\n")
    app.run(host="127.0.0.1", port=5000, debug=False)
