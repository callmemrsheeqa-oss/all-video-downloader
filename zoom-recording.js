function zoomRecordingUrl(raw) {
  let url;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  if (url.protocol !== 'https:' || url.username || url.password || url.port) return null;
  if (!/(^|\.)zoom\.(us|com)$/i.test(url.hostname)) return null;
  return /^\/rec(?:ording)?\/(share|play|download|webhook_download)\/[^/]+/.test(url.pathname) ? url : null;
}

function isZoomDownload(url) {
  return url && /^\/rec(?:ording)?\/(?:download|webhook_download)\//.test(url.pathname);
}
