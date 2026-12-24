// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The Williams Remote contributors
// This program comes with ABSOLUTELY NO WARRANTY. See the LICENSE file.
// Williams Remote - suggestions helper.
// Fetches YouTube's "watch next" list for a video, signed in as your account
// (via cookie.txt) so the choices match what the TV shows.
//
// Run:  node feed.mjs      (listens on 127.0.0.1:3001, only this computer can reach it)

import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Innertube, UniversalCache } from 'youtubei.js';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.WR_FEED_PORT || 3001);
const COOKIE_FILE = path.join(HERE, 'cookie.txt');
const LOG_FILE = path.join(HERE, 'feed.log');

// Errors go to the screen and to feed.log (kept under ~1 MB)
function logErr(...parts) {
  const line = `${new Date().toISOString()} ${parts.map((p) => (p?.stack || p?.message || String(p))).join(' ')}`;
  console.error(line);
  try {
    if (fs.existsSync(LOG_FILE) && fs.statSync(LOG_FILE).size > 1_000_000) fs.renameSync(LOG_FILE, LOG_FILE + '.old');
    fs.appendFileSync(LOG_FILE, line + '\n');
  } catch { /* ignore */ }
}

let yt = null;
async function getClient() {
  if (yt) return yt;
  let cookie;
  if (fs.existsSync(COOKIE_FILE)) {
    cookie = fs.readFileSync(COOKIE_FILE, 'utf8').trim();
    console.log('Signed in using cookie.txt');
  } else {
    console.log('No cookie.txt - suggestions will NOT be personalised');
  }
  yt = await Innertube.create({
    cookie,
    lang: 'en',
    location: 'GB',
    retrieve_player: false,
    cache: new UniversalCache(false),
  });
  return yt;
}

// Keep the last few VideoInfo objects so "load more" can continue them.
const cache = new Map(); // videoId -> { info, seen:Set }
function remember(id, entry) {
  cache.set(id, entry);
  while (cache.size > 10) cache.delete(cache.keys().next().value);
}

const text = (t) => (t == null ? '' : typeof t === 'string' ? t : (t.text ?? t.toString?.() ?? ''));

// Remember how to open each playlist/mix we've shown (its "tap" link from YouTube).
const playlistLinks = new Map(); // listId -> { endpoint, firstVideo }
function rememberPlaylist(id, entry) {
  playlistLinks.set(id, entry);
  while (playlistLinks.size > 200) playlistLinks.delete(playlistLinks.keys().next().value);
}

const ytThumb = (id) => `https://i.ytimg.com/vi/${id}/hqdefault.jpg`;
const firstBadge = (img) =>
  text(
    [img?.overlays, img?.primary_thumbnail?.overlays]
      .flat()
      .flatMap((o) => [...(o?.badges || []), o?.badge].filter(Boolean))
      .find((b) => b?.text)?.text,
  );

// Turn YouTube's mixed list into simple cards: videos, playlists and mixes. Skips Shorts and ads.
function toItems(feed, seen) {
  const out = [];
  for (const node of feed || []) {
    let item = null;
    const type = node?.type;

    if (type === 'CompactVideo' || type === 'Video' || type === 'GridVideo') {
      item = {
        kind: 'video',
        id: node.id,
        title: text(node.title),
        channel: text(node.author?.name),
        duration: text(node.duration?.text ?? node.duration),
      };
    } else if (type === 'LockupView' && node.content_type === 'VIDEO') {
      const rows = node.metadata?.metadata?.metadata_rows || [];
      item = {
        kind: 'video',
        id: node.content_id,
        title: text(node.metadata?.title),
        channel: text(rows[0]?.metadata_parts?.[0]?.text),
        duration: firstBadge(node.content_image),
      };
    } else if (type === 'LockupView' && (node.content_type === 'PLAYLIST' || node.content_type === 'PODCAST')) {
      const rows = node.metadata?.metadata?.metadata_rows || [];
      const ep = node.on_tap_endpoint;
      const firstVideo = ep?.payload?.videoId || null;
      item = {
        kind: 'playlist',
        id: node.content_id,
        title: text(node.metadata?.title),
        channel: text(rows[0]?.metadata_parts?.[0]?.text),
        count: firstBadge(node.content_image),
        first_video: firstVideo,
        thumb: firstVideo ? ytThumb(firstVideo) : node.content_image?.primary_thumbnail?.image?.[0]?.url,
      };
      rememberPlaylist(item.id, { endpoint: ep, firstVideo });
    } else if (type === 'CompactPlaylist' || type === 'CompactMix' || type === 'CompactRadio') {
      const firstVideo = node.first_video_id || node.endpoint?.payload?.videoId || null;
      item = {
        kind: 'playlist',
        id: node.id,
        title: text(node.title),
        channel: text(node.author?.name ?? node.author),
        count: text(node.video_count_short ?? node.video_count),
        first_video: firstVideo,
        thumb: firstVideo ? ytThumb(firstVideo) : node.thumbnails?.[0]?.url,
      };
      rememberPlaylist(item.id, { endpoint: node.endpoint, firstVideo });
    }

    if (!item?.id || seen.has(item.id)) continue;
    seen.add(item.id);
    if (item.kind === 'playlist') {
      item.is_mix = item.id.startsWith('RD');
      if (!item.count) item.count = item.is_mix ? 'Mix' : 'Playlist';
    }
    item.thumb = item.thumb || ytThumb(item.id);
    out.push(item);
  }
  return out;
}

// ---- open a playlist / mix ----
function playlistItem(node) {
  const n = node?.primary ?? node; // PlaylistPanelVideoWrapper -> PlaylistPanelVideo
  const id = n?.video_id ?? n?.id;
  if (!id || !/^[A-Za-z0-9_-]{11}$/.test(id)) return null;
  return {
    kind: 'video',
    id,
    title: text(n.title),
    channel: text(n.author?.name ?? n.author ?? n.short_byline),
    duration: text(n.duration?.text ?? n.duration),
    thumb: ytThumb(id),
  };
}

async function openPlaylist(listId, firstVideo) {
  const client = await getClient();
  const link = playlistLinks.get(listId);
  const first = firstVideo || link?.firstVideo || null;
  const errors = [];
  const attempt = async (name, fn) => {
    try {
      const r = await fn();
      if (r?.items?.length) { r.items = r.items.slice(0, 200); return r; }
      errors.push(`${name}: no videos`);
    } catch (e) { errors.push(`${name}: ${e?.message || e}`); }
    return null;
  };
  const fromPanel = (pl) => ({ id: listId, title: text(pl?.title), items: (pl?.contents || []).map(playlistItem).filter(Boolean) });

  // 1) Normal playlists: open the playlist page directly (most reliable, full list in order)
  if (!listId.startsWith('RD')) {
    const r = await attempt('getPlaylist', async () => {
      const pl = await client.getPlaylist(listId);
      let items = (pl.videos || []).map(playlistItem).filter(Boolean);
      let page = pl;
      while (page.has_continuation && items.length < 200) {     // long playlists come in pages
        page = await page.getContinuation();
        items = items.concat((page.videos || []).map(playlistItem).filter(Boolean));
      }
      return { id: listId, title: text(pl.info?.title), items };
    });
    if (r) return r;
  }

  // 2) Same as tapping it on YouTube: the watch page with the playlist panel (works for mixes too)
  if (link?.endpoint) {
    const r = await attempt('endpoint', async () => fromPanel((await client.getInfo(link.endpoint)).playlist));
    if (r) return r;
  }

  // 3) Ask for the watch page of the first video inside this playlist
  if (first) {
    const r = await attempt('next', async () => {
      const resp = await client.actions.execute('/next', { videoId: first, playlistId: listId, parse: true });
      const panel = resp?.contents_memo?.getType?.('PlaylistPanel')?.[0];
      if (panel) return fromPanel(panel);
      const vids = resp?.contents_memo?.getType?.('PlaylistPanelVideo') || [];
      return { id: listId, title: '', items: vids.map(playlistItem).filter(Boolean) };
    });
    if (r) return r;
  }

  logErr(`Playlist ${listId} could not be opened: ${errors.join(' | ')}`);
  // 4) Last resort: just offer the first video.
  if (first) {
    return { id: listId, title: '', items: [{ kind: 'video', id: first, title: 'Play from the start', channel: '', duration: '', thumb: ytThumb(first) }] };
  }
  throw new Error('Could not open playlist: ' + errors.join(' | '));
}

// ---- search, suggestions, home ----
// Unwrap the containers YouTube puts around results (rich grid items, shelves, sections).
function flatten(nodes, out = [], depth = 0) {
  for (const n of nodes || []) {
    if (!n || depth > 4) continue;
    if (n.type === 'RichItem') { if (n.content) out.push(n.content); continue; }
    const inner = n.contents ?? n.content?.contents ?? n.items ?? n.content?.items;
    if (['RichSection', 'Shelf', 'ItemSection', 'HorizontalList', 'VerticalList', 'RichShelf', 'ExpandedShelfContents', 'SectionList'].includes(n.type) && Array.isArray(inner)) {
      flatten(inner, out, depth + 1);
      continue;
    }
    out.push(n);
  }
  return out;
}

const searches = new Map(); // query -> { result, seen }
function rememberSearch(q, entry) {
  searches.set(q, entry);
  while (searches.size > 20) searches.delete(searches.keys().next().value);
}

async function searchFirst(q) {
  const client = await getClient();
  const result = await client.search(q);
  const seen = new Set();
  rememberSearch(q, { result, seen });
  return { query: q, items: toItems(flatten(result.results), seen), has_more: Boolean(result.has_continuation) };
}

async function searchMore(q) {
  const entry = searches.get(q);
  if (!entry) return searchFirst(q);
  if (!entry.result.has_continuation) return { items: [], has_more: false };
  const next = await entry.result.getContinuation();
  entry.result = next;
  return { items: toItems(flatten(next.results), entry.seen), has_more: Boolean(next.has_continuation) };
}

async function suggest(q) {
  const client = await getClient();
  const list = await client.getSearchSuggestions(q);
  return { suggestions: (list || []).map((x) => text(x)).filter(Boolean).slice(0, 8) };
}

let homeCache = null; // { feed, seen, at }
async function homeFirst() {
  const client = await getClient();
  if (!client.session?.logged_in) return { items: [], has_more: false, signed_in: false };
  const feed = await client.getHomeFeed();
  const seen = new Set();
  homeCache = { feed, seen, at: Date.now() };
  let nodes = flatten(feed.contents?.contents ?? feed.page_contents?.contents ?? []);
  let items = toItems(nodes, seen);
  if (!items.length) items = toItems([...(feed.videos || []), ...(feed.playlists || [])], seen);
  return { items, has_more: Boolean(feed.has_continuation), signed_in: true };
}

async function homeMore() {
  if (!homeCache?.feed?.has_continuation) return { items: [], has_more: false };
  const next = await homeCache.feed.getContinuation();
  homeCache.feed = next;
  const nodes = flatten(next.contents?.contents ?? next.page_contents?.contents ?? []);
  let items = toItems(nodes, homeCache.seen);
  if (!items.length) items = toItems([...(next.videos || [])], homeCache.seen);
  return { items, has_more: Boolean(next.has_continuation) };
}

async function firstPage(videoId) {
  const client = await getClient();
  const info = await client.getInfo(videoId);
  const seen = new Set([videoId]);
  remember(videoId, { info, seen });
  return {
    current: { id: videoId, title: text(info.basic_info?.title) },
    items: toItems(info.watch_next_feed, seen),
    has_more: Boolean(info.wn_has_continuation),
  };
}

async function morePage(videoId) {
  const entry = cache.get(videoId);
  if (!entry) return firstPage(videoId);
  if (!entry.info.wn_has_continuation) return { items: [], has_more: false };
  const next = await entry.info.getWatchNextContinuation();
  entry.info = next;
  return {
    items: toItems(next.watch_next_feed, entry.seen),
    has_more: Boolean(next.wn_has_continuation),
  };
}

function send(res, status, body) {
  res.writeHead(status, { 'content-type': 'application/json' });
  res.end(JSON.stringify(body));
}

http
  .createServer(async (req, res) => {
    const url = new URL(req.url, 'http://localhost');
    if (url.pathname === '/status') {
      let signed_in = false, error = null;
      try { signed_in = Boolean((await getClient()).session?.logged_in); }
      catch (e) { error = e?.message || String(e); yt = null; }
      return send(res, 200, { has_cookie: fs.existsSync(COOKIE_FILE), signed_in, error });
    }
    if (url.pathname === '/reload') {   // cookie.txt changed: start a fresh session
      yt = null;
      cache.clear();
      searches.clear();
      homeCache = null;
      return send(res, 200, { ok: true });
    }
    const q = (url.searchParams.get('q') || '').trim().slice(0, 150);
    try {
      if (url.pathname === '/search') {
        if (!q) return send(res, 400, { error: 'empty search' });
        return send(res, 200, url.searchParams.get('more') ? await searchMore(q) : await searchFirst(q));
      }
      if (url.pathname === '/suggest') return send(res, 200, q ? await suggest(q) : { suggestions: [] });
      if (url.pathname === '/home') return send(res, 200, url.searchParams.get('more') ? await homeMore() : await homeFirst());
    } catch (e) {
      logErr('Feed error:', url.pathname, q, e);
      return send(res, 500, { error: url.pathname === '/search' ? 'Search failed - try again' : 'Could not load' });
    }
    const v = url.searchParams.get('v') || '';
    const list = url.searchParams.get('list') || '';
    const okId = (s) => /^[A-Za-z0-9_-]{6,60}$/.test(s);
    try {
      if (url.pathname === '/playlist') {
        if (!okId(list)) return send(res, 400, { error: 'bad playlist id' });
        return send(res, 200, await openPlaylist(list, okId(v) ? v : null));
      }
      if (!okId(v)) return send(res, 400, { error: 'bad video id' });
      if (url.pathname === '/next') return send(res, 200, await firstPage(v));
      if (url.pathname === '/more') return send(res, 200, await morePage(v));
      return send(res, 404, { error: 'not found' });
    } catch (e) {
      logErr('Feed error:', url.pathname, url.search, e);
      yt = null; // start a fresh session next time (e.g. after cookie expiry)
      return send(res, 500, { error: url.pathname === '/playlist' ? 'Could not open that playlist' : 'Could not load suggestions' });
    }
  })
  .listen(PORT, '127.0.0.1', () => console.log(`Feed helper on http://127.0.0.1:${PORT}`));
