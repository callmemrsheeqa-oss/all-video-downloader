import io
import unittest
from unittest.mock import patch
import app


class YouTubeTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()
        self.data = {"url": "https://www.youtube.com/watch?v=jNQXAC9IVRw"}
        app.youtube_preview.cache_clear()
        app.yt_pause_until = 0
        self.addCleanup(setattr, app, "yt_pause_until", 0)

    def test_preview_without_player(self):
        with patch.object(app, "urlopen", return_value=io.BytesIO(b'{"title":"Example"}')) as fetch, \
             patch.object(app.yt_dlp.YoutubeDL, "extract_info") as extract:
            for url in [self.data["url"], "https://youtu.be/jNQXAC9IVRw?si=private",
                        "https://youtube.com/shorts/jNQXAC9IVRw"]:
                response = self.client.get("/info", query_string={"url": url})
                self.assertEqual(response.json["title"], "Example")
            self.assertEqual(fetch.call_count, 1)
            extract.assert_not_called()

    def test_unavailable_preview(self):
        with patch.object(app, "urlopen", side_effect=TimeoutError):
            self.assertTrue(self.client.get("/info", query_string=self.data).json["preview_only"])

    def test_rate_limit(self):
        def fail(ydl, *args, **kwargs):
            log = ydl.params["logger"]
            log.debug("[youtube] id: Downloading webpage")
            log.warning("HTTP Error 429: https://example.com/?token=SECRET")
            log.debug("[youtube] id: Downloading tv player API JSON")
            log.warning("HTTP Error 403: Forbidden")
            raise Exception("[youtube] id: Failed to extract any player response")
        with patch.object(app.yt_dlp.YoutubeDL, "extract_info", fail), self.assertLogs(app.app.logger) as logs:
            body = self.client.post("/download", json=self.data).get_data(as_text=True)
            self.assertIn("rate-limited", body)
            self.assertNotIn("SECRET", body + str(logs.output))
            self.assertIn("player-api/HTTP-403", str(logs.output))
            retry = self.client.post("/download", json=self.data)
            self.assertEqual(retry.status_code, 429)
            self.assertIn("Retry-After", retry.headers)

    def test_media_rejection(self):
        log = app.ExtractionLog("download")
        log.youtube = True
        error = Exception("unable to download video data: HTTP Error 403: Forbidden")
        self.assertIn("403", log.public_error(error))
        self.assertEqual(log.failures, ["media/HTTP-403"])
        self.assertEqual(app.yt_pause_until, 0)
