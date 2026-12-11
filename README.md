# All Video Downloader

Paste a public video link, choose video with audio, silent video, or MP3, and select a quality. Video quality is a maximum resolution and depends on the formats the site offers. Files are available for five minutes after processing.

Paste a Zoom recording URL and click Download. Direct Zoom download links open immediately. For share or play links the server looks for a download link offered by Zoom. If one is unavailable, the page shows a recording-access link.

## Run locally

Install Python 3.12, FFmpeg (on PATH), and Node.js 22 or newer for YouTube extraction. From the repository directory run:

```sh
python -m pip install -r requirements.txt
python app.py
```

Open http://localhost:5000. Both pages and the API run on that address.

## Render

Deploy the included render.yaml as a Blueprint. For an existing Python web service, set the build command to `bash build.sh` and the start command to `python -m gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 8 app:app`. Use one instance because generated files are temporary and local to the service.

Private, DRM-protected, region-restricted, and live videos are outside the supported flow. Some platforms also restrict requests from cloud hosting providers. Source errors appear on the download page.
