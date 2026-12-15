// Lists a Hongguo series and resolves one episode through the openhongguo SDK.
// stdout is one JSON object. Diagnostics stay on stderr.
import { pathToFileURL } from 'node:url';

const packageRoot = process.argv[2];
const profilePath = process.argv[3];
const command = process.argv[4];
const arg = process.argv[5];
const sdk = await import(pathToFileURL(`${packageRoot}/index.js`).href);
const { createClient, fileProfileStore } = sdk;

function rankStream(row) {
  const codec = String(row.codec || '').toLowerCase();
  if (codec === 'bytevc2') return -1;
  let score = 0;
  if (['h264', 'avc', 'avc1'].includes(codec)) score += 2_000_000;
  else if (['h265', 'hevc', 'hvc1', 'bytevc1'].includes(codec)) score += 1_000_000;
  const height = Number(row.height) || Number(String(row.definition || '').replace(/\D/g, '')) || 0;
  score += height;
  if (row.hls || row.dash) score -= 500_000;
  return score;
}

function playableStreams(streams) {
  return (streams || [])
    .filter((row) => row && (row.url || row.backup_url) && rankStream(row) >= 0)
    .sort((a, b) => rankStream(b) - rankStream(a));
}

function streamUrls(streams) {
  const urls = [];
  for (const row of playableStreams(streams)) {
    for (const item of [row.url, row.backup_url]) {
      const text = String(item || '');
      if (text.startsWith('http') && !urls.includes(text)) urls.push(text);
    }
  }
  return urls;
}

const client = await createClient({
  profile: fileProfileStore(profilePath),
  timeoutMs: 20000,
});

if (command === 'list') {
  const details = await client.getSeriesBatch([arg]);
  const detail = Array.isArray(details) ? details[0] : null;
  const series = detail?.series || {};
  let rows = Array.isArray(detail?.episodes) ? detail.episodes.slice() : [];
  const wanted = Number(series.episode_count) || rows.length;
  if (rows.length < wanted) {
    let cursor = '';
    const seen = new Set(rows.map((row) => String(row.id || '')));
    for (let page = 0; page < 40 && rows.length < wanted; page += 1) {
      const chunk = await client.listEpisodes(arg, cursor ? { cursor } : {});
      const items = chunk?.items || [];
      if (!items.length) break;
      for (const item of items) {
        const id = String(item?.id || '');
        if (!id || seen.has(id)) continue;
        seen.add(id);
        rows.push(item);
      }
      if (!chunk?.has_more || !chunk.cursor) break;
      cursor = chunk.cursor;
    }
  }
  rows.sort((a, b) => (Number(a.number) || 0) - (Number(b.number) || 0));
  process.stdout.write(JSON.stringify({
    series_id: String(series.id || arg),
    title: String(series.title || ''),
    total: wanted || rows.length,
    episodes: rows.map((row, index) => ({
      vid: String(row.id || ''),
      index: Number(row.number) > 0 ? Number(row.number) : index + 1,
      title: String(row.title || ''),
    })).filter((row) => /^\d{1,30}$/.test(row.vid)),
  }));
} else if (command === 'play') {
  const result = await client.resolvePlayback(arg);
  const playback = result?.playback || {};
  const urls = streamUrls(playback.streams);
  const stream = playableStreams(playback.streams)[0] || null;
  process.stdout.write(JSON.stringify({
    url: urls[0] || '',
    backup_url: stream?.backup_url || urls[1] || '',
    urls,
    key: result?.contentKey?.key || '',
    codec: stream?.codec || '',
    duration: playback.duration_seconds || 0,
  }));
} else {
  throw new Error('unknown command');
}
