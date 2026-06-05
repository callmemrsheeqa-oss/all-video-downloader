import os
import uuid
import threading
import time
import json
import re
import queue

import imageio_ffmpeg
from flask import Flask, request, jsonify, send_file, Response, stream_with_context
from flask_cors import CORS
import yt_dlp

# ── ffmpeg path for yt-dlp (installed via imageio) ────────────────────────
os.environ["FFMPEG_BINARY"] = imageio_ffmpeg.get_ffmpeg_exe()

# ── Port from environment (Render sets this automatically) ────────────────
port = int(os.environ.get('PORT', 5000))

app = Flask(__name__)
CORS(app)

DOWNLOAD_DIR = os.path.join('/tmp', 'downloads')
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

# ── In-memory file registry (job_id → filepath + filename) ────────────────
FILE_REGISTRY = {}

# ── Clean a string so it's safe as a filename ─────────────────────────────
def safe_filename(name):
    name = re.sub(r'[\\/*?:"<>|]', '', name)
    name = name.strip().strip('.')
    return name[:180] if name else 'download'

# ── Delete file after delay ────────────────────────────────────────────────
def delete_after_delay(path, delay=300):
    def _del():
        time.sleep(delay)
        try:
            os.remove(path)
        except Exception:
            pass
    threading.Thread(target=_del, daemon=True).start()

# ── Build yt-dlp options ───────────────────────────────────────────────────
def build_ydl_opts(dtype, quality, out_path, progress_hook=None):
    outtmpl = os.path.join(out_path, '%(title)s.%(ext)s')
    hooks   = [progress_hook] if progress_hook else []

    def height(q):
        return q.replace('p', '')

    if dtype == 'ao':
        return {
            'format': 'bestaudio/best',
            'outtmpl': outtmpl,
            'postprocessors': [{
                'key': 'FFmpegExtractAudio',
                'preferredcodec': 'mp3',
                'preferredquality': quality,
            }],
            'progress_hooks': hooks,
            'quiet': True,
            'no_warnings': True,
        }
    elif dtype == 'vo':
        h = height(quality)
        return {
            'format': f'bestvideo[height<={h}][ext=mp4]/bestvideo[height<={h}]/bestvideo',
            'outtmpl': outtmpl,
            'progress_hooks': hooks,
            'quiet': True,
            'no_warnings': True,
        }
    else:  # av — video + audio merged
        h = height(quality)
        return {
            'format': (
                f'bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]/'
                f'bestvideo[height<={h}]+bestaudio/best[height<={h}]/best'
            ),
            'outtmpl': outtmpl,
            'merge_output_format': 'mp4',
            'progress_hooks': hooks,
            'quiet': True,
            'no_warnings': True,
        }

# ══════════════════════════════════════════════════════════════════════════
#  GET /info  — fetch video metadata
# ══════════════════════════════════════════════════════════════════════════
@app.route('/info', methods=['GET'])
def get_info():
    url = request.args.get('url', '').strip()
    if not url:
        return jsonify({'error': 'No URL provided'}), 400
    try:
        opts = {'quiet': True, 'no_warnings': True, 'skip_download': True}
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        return jsonify({
            'title':     info.get('title', 'Unknown'),
            'thumbnail': info.get('thumbnail', ''),
            'duration':  info.get('duration', 0),
            'uploader':  info.get('uploader', ''),
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 400

# ══════════════════════════════════════════════════════════════════════════
#  POST /download  — stream SSE progress, then register file for download
# ══════════════════════════════════════════════════════════════════════════
@app.route('/download', methods=['POST'])
def download():
    data    = request.get_json(force=True)
    url     = data.get('url', '').strip()
    dtype   = data.get('dtype', 'av')
    quality = data.get('quality', '1080p')

    if not url:
        return jsonify({'error': 'No URL provided'}), 400

    job_id  = str(uuid.uuid4())
    job_dir = os.path.join(DOWNLOAD_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)

    def generate():
        result    = {}
        error_box = []
        q         = queue.Queue()

        def hook_fn(d):
            if d['status'] == 'downloading':
                pct = re.sub(r'\x1b\[[0-9;]*m', '', d.get('_percent_str', '?').strip())
                spd = re.sub(r'\x1b\[[0-9;]*m', '', d.get('_speed_str',   '?').strip())
                eta = re.sub(r'\x1b\[[0-9;]*m', '', d.get('_eta_str',     '?').strip())
                q.put(json.dumps({'type': 'progress', 'percent': pct, 'speed': spd, 'eta': eta}))
            elif d['status'] == 'finished':
                q.put(json.dumps({'type': 'processing'}))

        def run():
            try:
                opts = build_ydl_opts(dtype, quality, job_dir, hook_fn)
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([url])
                files = os.listdir(job_dir)
                if files:
                    result['filepath'] = os.path.join(job_dir, files[0])
                    result['filename']  = files[0]
                else:
                    error_box.append('No output file found')
            except Exception as e:
                error_box.append(str(e))
            finally:
                q.put(None)  # sentinel

        t = threading.Thread(target=run, daemon=True)
        t.start()

        while True:
            try:
                item = q.get(timeout=300)
            except Exception:
                yield f'data: {json.dumps({"type":"error","message":"Timeout"})}\n\n'
                break
            if item is None:
                break
            yield f'data: {item}\n\n'

        t.join()

        if error_box:
            yield f'data: {json.dumps({"type":"error","message":error_box[0]})}\n\n'
            return

        fp = result.get('filepath')
        fn = result.get('filename', 'download')

        if not fp or not os.path.exists(fp):
            yield f'data: {json.dumps({"type":"error","message":"File not found after download"})}\n\n'
            return

        FILE_REGISTRY[job_id] = {'path': fp, 'name': fn}
        delete_after_delay(fp, delay=300)

        yield f'data: {json.dumps({"type":"done","filename":fn,"file_id":job_id})}\n\n'

    return Response(
        stream_with_context(generate()),
        mimetype='text/event-stream',
        headers={'X-Accel-Buffering': 'no', 'Cache-Control': 'no-cache'},
    )

# ══════════════════════════════════════════════════════════════════════════
#  GET /file/<file_id>  — serve completed file with correct original name
# ══════════════════════════════════════════════════════════════════════════
@app.route('/file/<file_id>', methods=['GET'])
def serve_file(file_id):
    entry = FILE_REGISTRY.get(file_id)
    if not entry:
        return jsonify({'error': 'File not found or expired'}), 404

    filepath = entry['path']
    filename = entry['name']

    if not os.path.exists(filepath):
        return jsonify({'error': 'File has been deleted'}), 410

    return send_file(filepath, as_attachment=True, download_name=filename)

# ══════════════════════════════════════════════════════════════════════════
if __name__ == '__main__':
    print("✅  Backend running →  http://localhost:5000")
    app.run(host='0.0.0.0', port=port, threaded=True)
