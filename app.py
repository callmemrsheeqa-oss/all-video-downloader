import json
from html.parser import HTMLParser
import os
import re
from pathlib import Path
from queue import Empty, Queue
import shutil
import subprocess
import tempfile
import threading
from urllib.parse import parse_qs, quote, urljoin, urlsplit
import uuid

from werkzeug.utils import secure_filename
from flask import Flask, Response, abort, jsonify, request, send_file
from flask_cors import CORS
import imageio_ffmpeg
import yt_dlp
from yt_dlp.extractor.zoom import ZoomIE

app = Flask(__name__, static_folder=None)
CORS(app, origins=["https://callmemrsheeqa-oss.github.io"])
ROOT = Path(__file__).resolve().parent
PLATFORMS = json.loads((ROOT / "platforms.json").read_text())
ASSETS = {"index.html", "secondpage.html", "index.css", "secondpage.css",
          "bgwallpaper.jpg", "platforms.json", "zoom-recording.js"}
DOWNLOADS = Path(tempfile.mkdtemp(prefix="video-downloads-"))
FFMPEG = shutil.which("ffmpeg")
if not FFMPEG:
    binary = DOWNLOADS / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    shutil.copy2(imageio_ffmpeg.get_ffmpeg_exe(), binary)
    FFMPEG = str(binary)
QUALITIES = {"av": "144p 240p 360p 480p 720p 1080p 1440p 2160p 4320p".split(),
             "ao": "48 64 96 128 192 256 320".split()}
QUALITIES["vo"] = QUALITIES["av"]


@app.get("/")
@app.get("/<name>")
def page(name="index.html"):
    if name not in ASSETS:
        abort(404)
    return send_file(ROOT / name)


def supported(url):
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        return (parts.scheme in ("http", "https") and parts.username is None
                and parts.port in (None, 80, 443)
                and any(host == d or host.endswith("." + d) for d in PLATFORMS))
    except (ValueError, TypeError):
        return False


def options():
    return {"quiet": True, "noprogress": True, "noplaylist": True,
            "socket_timeout": 25, "playlistend": 1,
            "ffmpeg_location": FFMPEG,
            "js_runtimes": {"node": {}, "deno": {}}}


def source_error(exc):
    message = str(exc)
    if "confirm you’re not a bot" in message or "only works when logged-in" in message:
        return "This platform requires sign-in from the hosting server. Use the official download options below."
    return message


def zoom_url(value, kinds):
    if not isinstance(value, str):
        return False
    try:
        parts = urlsplit(value)
        return (parts.scheme == "https" and parts.port in (None, 443)
                and parts.username is None
                and re.fullmatch(r"(?:[a-z0-9-]+\.)*zoom\.(?:us|com)", parts.hostname or "")
                and re.fullmatch(r"/rec(?:ording)?/(?:" + kinds + r")/[\w.~/-]+", parts.path))
    except ValueError:
        return False


class DownloadLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)


def offered_zoom_download(base, metadata):
    """Prefer an explicitly offered video file in Zoom recording metadata."""
    if not isinstance(metadata, dict):
        return None
    files = metadata.get("recording_files") or metadata.get("recordingFiles") or []
    candidates = [metadata]
    recording = metadata.get("recording")
    if isinstance(recording, dict):
        candidates.append(recording)
    if isinstance(files, list):
        candidates.extend(item for item in files if isinstance(item, dict)
                          and str(item.get("file_type") or item.get("fileType")).lower() == "mp4")
    for item in candidates:
        href = item.get("download_url") or item.get("downloadUrl")
        if isinstance(href, str):
            target = urljoin(base, href)
            if zoom_url(target, "download|webhook_download"):
                return target
    return None


def zoom_download_link(url, extractor):
    from_share = False
    for _ in range(2):
        webpage = extractor._download_webpage(url, None)
        links = DownloadLinks()
        links.feed(webpage)
        for href in links.links:
            target = urljoin(url, href)
            if zoom_url(target, "download|webhook_download"):
                return target
        data = extractor._get_page_data(webpage, None)
        if not isinstance(data, dict):
            break
        offered = offered_zoom_download(url, data)
        if offered:
            return offered
        if data.get("fileId"):
            endpoint = "/nws/recording/1.0/play/info/" + quote(str(data["fileId"]), safe="")
            params = parse_qs(urlsplit(url).query)
            query = {key: params[key][-1] for key in ("startTime", "continueMode") if key in params}
            if from_share:
                query["continueMode"] = "true"
            response = extractor._download_json(urljoin(url, endpoint), None, query=query)
            return offered_zoom_download(url, response.get("result"))
        if not data.get("meetingId"):
            break
        endpoint = "/nws/recording/1.0/play/share-info/" + quote(str(data["meetingId"]), safe="")
        result = extractor._download_json(urljoin(url, endpoint), None).get("result") or {}
        offered = offered_zoom_download(url, result)
        if offered:
            return offered
        redirect = urljoin(url, result.get("redirectUrl") or "")
        if not zoom_url(redirect, "play"):
            break
        from_share = True
        url = redirect
    return None


@app.post("/zoom-download")
def zoom_download():
    data = request.get_json(silent=True)
    url = data.get("url") if isinstance(data, dict) else None
    if not zoom_url(url, "share|play"):
        return jsonify(error="Enter a Zoom recording share or play link."), 400
    try:
        with yt_dlp.YoutubeDL(options()) as ydl:
            target = zoom_download_link(url, ZoomIE(ydl))
    except yt_dlp.utils.YoutubeDLError:
        return jsonify(error="The server could not read the Zoom recording page. Check the link or retry."), 502
    if not target:
        return jsonify(error="No downloadable recording file was listed for this link. Check whether Zoom shows a Download button."), 422
    return jsonify(url=target), 200, {"Cache-Control": "no-store"}


def single_video(info):
    if not info or info.get("_type") in ("playlist", "multi_video"):
        raise ValueError("Paste a link to one video.")
    if info.get("is_live"):
        raise ValueError("Choose a finished video instead of a live stream.")


@app.get("/info")
def info():
    url = request.args.get("url", "").strip()
    if not supported(url):
        return jsonify(error="Enter a video URL from a supported site."), 400
    try:
        with yt_dlp.YoutubeDL(options()) as ydl:
            video = ydl.extract_info(url, download=False)
            single_video(video)
        return jsonify({key: video.get(key) for key in
                        ("title", "thumbnail", "duration", "uploader")})
    except Exception as exc:
        return jsonify(error=source_error(exc)), 400


def download_media(url, dtype, quality, folder, progress):
    opts = options()
    opts.update(outtmpl=str(folder / "media.%(ext)s"), progress_hooks=[progress])
    if dtype == "ao":
        opts.update(format="bestaudio/best", postprocessors=[{
            "key": "FFmpegExtractAudio", "preferredcodec": "mp3",
            "preferredquality": quality}])
    else:
        cap = f"[height<=?{quality[:-1]}]"
        if dtype == "vo":
            opts["format"] = f"bestvideo{cap}[ext=mp4]/bestvideo{cap}/best{cap}"
        else:
            opts.update(format=f"bestvideo{cap}[ext=mp4]+bestaudio[ext=m4a]/"
                               f"bestvideo{cap}+bestaudio/best{cap}",
                        merge_output_format="mp4")

    with yt_dlp.YoutubeDL(opts) as ydl:
        video = ydl.extract_info(url, download=False)
        single_video(video)
        result = ydl.process_ie_result(video, download=True)
    media = Path(result["requested_downloads"][0]["filepath"])
    if dtype == "vo" and result.get("acodec") != "none":
        silent = folder / ("silent" + media.suffix)
        subprocess.run([FFMPEG, "-nostdin", "-loglevel", "error", "-i", str(media),
                        "-map", "0:v:0", "-c:v", "copy", "-an", str(silent)], check=True)
        media.unlink()
        media = silent
    if not media.is_file():
        raise ValueError("The source did not produce a media file.")
    title = yt_dlp.utils.sanitize_filename(video.get("title") or "download")[:150]
    return media.name, title + media.suffix


@app.post("/convert")
def convert_copy():
    # Limit multipart data before Flask parses it.
    request.max_content_length = 65 * 1024 * 1024
    upload = request.files.get("file")
    dtype = request.form.get("dtype", "")
    quality = request.form.get("quality", "")
    if not upload or quality not in QUALITIES.get(dtype, []):
        return jsonify(error="Choose an MP4 file, download type and quality."), 400

    with tempfile.TemporaryDirectory(dir=DOWNLOADS) as tmp:
        source = Path(tmp) / "source.mp4"
        upload.save(source)
        suffix = ".mp3" if dtype == "ao" else ".mp4"
        output = Path(tmp) / ("output" + suffix)
        cmd = [FFMPEG, "-nostdin", "-loglevel", "error", "-protocol_whitelist", "file,pipe",
               "-f", "mov", "-i", str(source), "-map_metadata", "-1", "-threads", "1"]
        if dtype == "ao":
            cmd += ["-map", "0:a:0", "-vn", "-c:a", "libmp3lame", "-b:a", quality + "k"]
        else:
            height = int(quality[:-1])
            cmd += ["-map", "0:v:0", "-vf", f"scale=-2:trunc(min(ih\\,{height})/2)*2",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
            cmd += ["-an"] if dtype == "vo" else ["-map", "0:a:0?", "-c:a", "aac"]
        try:
            subprocess.run(cmd + ["-fs", "96M", str(output)], check=True, timeout=180)
        except subprocess.TimeoutExpired:
            return jsonify(error="This video took too long. Try a shorter clip."), 422
        except subprocess.CalledProcessError:
            return jsonify(error="Check that your MP4 contains the selected audio or video track."), 422
        if output.stat().st_size >= 95 * 1024 * 1024:
            return jsonify(error="Output is too large. Choose a smaller quality or shorter clip."), 422
        filename = (secure_filename(Path(upload.filename or "video").stem) or "video") + suffix
        # A separate temporary stream can outlive the job directory on Windows too.
        handle = tempfile.TemporaryFile()
        with output.open("rb") as media:
            shutil.copyfileobj(media, handle)
        handle.seek(0)
        return send_file(handle, as_attachment=True, download_name=filename)


@app.post("/download")
def download():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Expected a JSON download request."), 400
    url, dtype = data.get("url"), data.get("dtype", "av")
    quality = data.get("quality", "192" if dtype == "ao" else "1080p")
    if not isinstance(url, str) or not supported(url.strip()):
        return jsonify(error="Enter a video URL from a supported site."), 400
    if not isinstance(dtype, str) or quality not in QUALITIES.get(dtype, []):
        return jsonify(error="Choose a valid download type and quality."), 400

    job = uuid.uuid4()
    folder = DOWNLOADS / str(job)
    folder.mkdir()
    events = Queue()

    def progress(item):
        if item["status"] == "downloading":
            events.put(dict(type="progress", percent=item.get("_percent_str", "").strip(),
                            speed=item.get("_speed_str", ""), eta=item.get("_eta_str", "")))
        elif item["status"] == "finished":
            events.put(dict(type="processing"))

    def work():
        try:
            path, name = download_media(url.strip(), dtype, quality, folder, progress)
            (folder / "ready.json").write_text(json.dumps([path, name]))
            timer = threading.Timer(300, shutil.rmtree, args=(folder, True))
            timer.daemon = True
            timer.start()
            events.put(dict(type="done", filename=name, file_id=str(job)))
        except Exception as exc:
            shutil.rmtree(folder, ignore_errors=True)
            events.put(dict(type="error", message=source_error(exc)))
        finally:
            events.put(None)

    def stream():
        threading.Thread(target=work, daemon=True).start()
        yield ": connected\n\n"
        while True:
            try:
                event = events.get(timeout=12)
            except Empty:
                yield ": waiting\n\n"
                continue
            if event is None:
                return
            yield f"data: {json.dumps(event)}\n\n"

    return Response(stream(), mimetype="text/event-stream",
                    headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"})


@app.get("/file/<uuid:job>")
def file(job):
    folder = DOWNLOADS / str(job)
    try:
        path, name = json.loads((folder / "ready.json").read_text())
        return send_file(folder / path, as_attachment=True, download_name=name)
    except FileNotFoundError:
        return jsonify(error="File expired or unavailable. Start a new download."), 404


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), threaded=True)
