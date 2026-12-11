function zoomRecordingUrl(raw) {
  let url;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  if (url.protocol !== 'https:' || url.username || url.password || url.port) return null;
  if (!/(^|\.)zoom\.(us|com)$/i.test(url.hostname)) return null;
  return /^\/rec(?:ording)?\/(share|play|download)\/[^/]+/.test(url.pathname) ? url : null;
}
