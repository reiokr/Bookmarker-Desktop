"""Local chunked range-caching HTTP proxy for YouTube googlevideo streams.

googlevideo throttles long sequential downloads (requests without a bounded
``Range`` header) to roughly 16 KB/s, while bounded range requests are served
at full speed.  QtMultimedia's FFmpeg backend opens remote mp4 URLs as one
open-ended stream, so video starves (freezes / stop frames) and audio lags
behind, making the old sync logic restart the audio over and over.

This module hides that behind a tiny localhost HTTP server: upstream bytes are
fetched in 1 MiB bounded Range requests at full speed into a sparse temporary
file, prefetched a few MiB ahead of the read position, and QMediaPlayer reads
from ``http://127.0.0.1:<port>/s/<token>`` with normal Range support.
"""
from __future__ import annotations

import http.server
import os
import re
import secrets
import socketserver
import tempfile
import threading
import time
from typing import Any
from urllib.parse import urljoin, urlparse

import requests

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "BookmarkerDesktop/1.0 (native Qt app)"
)
CHUNK_SIZE = 1 << 20  # 1 MiB bounded Range requests
PREFETCH_CHUNKS = 12  # keep up to ~12 MiB ahead of the player
_FETCH_TIMEOUT = (6.0, 25.0)


class StreamError(RuntimeError):
    """A chunk could not be fetched from upstream."""


class StreamClosed(RuntimeError):
    """The stream was released while a read or fetch was in progress."""


class StreamStore:
    """Chunked range cache for one remote stream, backed by a temp file."""

    def __init__(
        self,
        url: str,
        content_length: int = 0,
        content_type: str = "application/octet-stream",
        chunk_size: int = CHUNK_SIZE,
        prefetch_chunks: int = PREFETCH_CHUNKS,
    ):
        self.url = url
        self.content_type = (content_type or "application/octet-stream").split(";")[0].strip() or "application/octet-stream"
        try:
            self.length = max(0, int(content_length or 0))
        except (TypeError, ValueError):
            self.length = 0
        self.chunk_size = int(chunk_size)
        self.prefetch_chunks = int(prefetch_chunks)
        self.cond = threading.Condition(threading.RLock())
        self.done: set[int] = set()
        self.inflight: dict[int, threading.Event] = {}
        self.failed: dict[int, str] = {}
        self.read_pos = 0
        self.stop = False
        self.closed = False
        fd, self.path = tempfile.mkstemp(prefix="bookmarker-stream-", suffix=".part")
        os.close(fd)
        self._file: Any = open(self.path, "r+b")
        self._prefetch = threading.Thread(target=self._prefetch_loop, name="bm-stream-prefetch", daemon=True)
        self._prefetch.start()

    # ---------------- public API ----------------
    def total_chunks(self) -> int | None:
        with self.cond:
            if self.length <= 0:
                return None
            return (self.length + self.chunk_size - 1) // self.chunk_size

    def set_read_pos(self, pos: int) -> None:
        with self.cond:
            self.read_pos = max(0, int(pos))
            self.cond.notify_all()

    def read_chunk(self, idx: int) -> bytes:
        with self.cond:
            if self.closed or self.stop:
                raise StreamClosed("stream closed")
            if idx in self.done:
                return self._read_cached(idx)
            if idx in self.failed:
                raise StreamError(self.failed[idx])
            ev = self.inflight.get(idx)
            if ev is None:
                ev = threading.Event()
                self.inflight[idx] = ev
                threading.Thread(
                    target=self._fetch_chunk, args=(idx,), name="bm-stream-fetch", daemon=True
                ).start()
        if not ev.wait(timeout=45.0):
            raise StreamError("timeout waiting for stream chunk")
        with self.cond:
            if self.closed or self.stop:
                raise StreamClosed("stream closed")
            if idx in self.done:
                return self._read_cached(idx)
            raise StreamError(self.failed.get(idx, "stream chunk failed"))

    def close(self) -> None:
        with self.cond:
            if self.closed:
                return
            self.stop = True
            self.closed = True
            for ev in self.inflight.values():
                ev.set()
            self.cond.notify_all()
        try:
            self._prefetch.join(timeout=1.5)
        except Exception:  # noqa: BLE001
            pass
        with self.cond:
            try:
                self._file.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            os.unlink(self.path)
        except OSError:
            pass

    # ---------------- internals ----------------
    def _read_cached(self, idx: int) -> bytes:
        with self.cond:
            if self.closed:
                raise StreamClosed("stream closed")
            try:
                self._file.seek(idx * self.chunk_size)
                return self._file.read(self.chunk_size)
            except (ValueError, OSError) as exc:
                raise StreamError(str(exc)) from exc

    def _fail_chunk(self, idx: int, message: str, ev: threading.Event | None = None) -> None:
        with self.cond:
            if self.stop:
                if ev is not None:
                    ev.set()
                return
            self.failed[idx] = message
            self.inflight.pop(idx, None)
            if ev is not None:
                ev.set()
            self.cond.notify_all()

    def _fetch_chunk(self, idx: int) -> None:
        start = idx * self.chunk_size
        end = start + self.chunk_size - 1
        with self.cond:
            ev = self.inflight.get(idx)
            if self.closed or self.stop:
                if ev is not None:
                    ev.set()
                return
            total = self.length
        if total and start >= total:
            with self.cond:
                self.done.add(idx)
                self.inflight.pop(idx, None)
                if ev is not None:
                    ev.set()
                self.cond.notify_all()
            return
        if total:
            end = min(end, total - 1)
        last_error = ""
        for attempt in range(3):
            try:
                resp = requests.get(
                    self.url,
                    headers={
                        "User-Agent": USER_AGENT,
                        "Range": f"bytes={start}-{end}",
                        "Accept-Encoding": "identity",
                    },
                    timeout=_FETCH_TIMEOUT,
                    stream=True,
                )
                try:
                    if resp.status_code == 416:
                        # Range not satisfiable: the stream ended before this chunk.
                        cr = resp.headers.get("Content-Range") or ""
                        if "/" in cr and cr.rsplit("/", 1)[1].isdigit():
                            with self.cond:
                                self.length = int(cr.rsplit("/", 1)[1])
                        with self.cond:
                            self.done.add(idx)
                            self.inflight.pop(idx, None)
                            if ev is not None:
                                ev.set()
                            self.cond.notify_all()
                        return
                    if resp.status_code not in (200, 206):
                        raise StreamError(f"HTTP {resp.status_code}")
                    if resp.status_code == 200 and start > 0:
                        raise StreamError("upstream ignored Range request")
                    cr = resp.headers.get("Content-Range") or ""
                    if "/" in cr:
                        total_part = cr.rsplit("/", 1)[1].strip()
                        if total_part.isdigit():
                            with self.cond:
                                if self.length <= 0:
                                    self.length = int(total_part)
                    elif resp.status_code == 200:
                        clen = resp.headers.get("Content-Length") or ""
                        if clen.isdigit():
                            with self.cond:
                                if self.length <= 0:
                                    self.length = int(clen)
                    data = bytearray()
                    max_bytes = self.chunk_size if not self.length else min(self.chunk_size, max(0, self.length - start))
                    for part in resp.iter_content(65536):
                        if self.closed or self.stop:
                            return
                        if not part:
                            continue
                        data.extend(part)
                        if len(data) >= max_bytes:
                            break
                    if len(data) > max_bytes:
                        del data[max_bytes:]
                finally:
                    resp.close()
                with self.cond:
                    if self.closed or self.stop:
                        if ev is not None:
                            ev.set()
                        return
                    if not data and start > 0:
                        # Empty range response: record end of stream.
                        self.length = start
                    else:
                        if self.length <= 0 and len(data) < self.chunk_size:
                            self.length = start + len(data)
                        try:
                            self._file.seek(start)
                            self._file.write(bytes(data))
                            self._file.flush()
                        except (ValueError, OSError) as exc:
                            self.failed[idx] = str(exc)
                            self.inflight.pop(idx, None)
                            if ev is not None:
                                ev.set()
                            self.cond.notify_all()
                            return
                    self.done.add(idx)
                    self.inflight.pop(idx, None)
                    if ev is not None:
                        ev.set()
                    self.cond.notify_all()
                return
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)
                if self.closed or self.stop:
                    with self.cond:
                        self.inflight.pop(idx, None)
                        if ev is not None:
                            ev.set()
                    return
                if attempt < 2:
                    time.sleep(0.3 * (attempt + 1))
        self._fail_chunk(idx, last_error or "stream fetch failed", ev)

    def _prefetch_loop(self) -> None:
        while True:
            with self.cond:
                while True:
                    if self.closed or self.stop:
                        return
                    tc = (self.length + self.chunk_size - 1) // self.chunk_size if self.length > 0 else None
                    start = self.read_pos // self.chunk_size
                    hi = start + self.prefetch_chunks
                    if tc is not None:
                        hi = min(hi, tc)
                    target = None
                    for i in range(start, hi):
                        if i not in self.done and i not in self.inflight and i not in self.failed:
                            target = i
                            break
                    if target is None:
                        self.cond.wait(timeout=0.4)
                        continue
                    ev = threading.Event()
                    self.inflight[target] = ev
                    break
            self._fetch_chunk(target)


class HlsSession:
    """Rewrites a remote HLS master/media playlist to localhost segment URLs.

    Rumble's long VOD/live playlists use ``*.tar?r_file=media-N.ts`` segment
    URLs that FFmpeg's HLS demuxer rejects by extension. Rewriting them to
    plain ``.ts`` paths on localhost keeps the player's native HLS support.
    """

    def __init__(self, token: str, master_url: str) -> None:
        self.token = token
        self.master_url = master_url
        self.lock = threading.RLock()
        self.segments: dict[int, str] = {}
        self.closed = False
        self._vod_playlist = ""
        self._vod_ready = False

    def _fetch_text(self, url: str) -> str:
        resp = requests.get(
            url, headers={"User-Agent": USER_AGENT}, timeout=(6.0, 20.0)
        )
        if int(getattr(resp, "status_code", 0) or 0) != 200:
            raise StreamError(f"upstream playlist returned {getattr(resp, 'status_code', 0)}")
        return str(resp.text or "")

    def _choose_variant(self, master_text: str, master_url: str) -> str:
        variants: list[tuple[int, int, str]] = []
        lines = [ln.strip() for ln in master_text.splitlines()]
        i = 0
        while i < len(lines):
            line = lines[i]
            if line.startswith("#EXT-X-STREAM-INF:"):
                res_m = re.search(r"RESOLUTION=(\d+)x(\d+)", line)
                bw_m = re.search(r"BANDWIDTH=(\d+)", line)
                height = int(res_m.group(2)) if res_m else 0
                bandwidth = int(bw_m.group(1)) if bw_m else 0
                j = i + 1
                while j < len(lines) and (not lines[j] or lines[j].startswith("#")):
                    j += 1
                if j < len(lines):
                    variants.append((height, bandwidth, urljoin(master_url, lines[j])))
                    i = j
            i += 1
        if not variants:
            return ""

        def score(item: tuple[int, int, str]) -> tuple[int, int]:
            height, bandwidth, _url = item
            if height > 1080:
                h_penalty = -height
            else:
                h_penalty = -abs(height - 720)
            return (h_penalty, bandwidth)

        variants.sort(key=score, reverse=True)
        return variants[0][2]

    def render_playlist(self) -> str:
        with self.lock:
            if self.closed:
                raise StreamClosed("hls session closed")
            if self._vod_ready and self._vod_playlist:
                return self._vod_playlist
            master_text = self._fetch_text(self.master_url)
            variant_url = self._choose_variant(master_text, self.master_url)
            variant_text = (
                self._fetch_text(variant_url) if variant_url else master_text
            )
            base_url = variant_url or self.master_url
            seq = 0
            seq_m = re.search(r"#EXT-X-MEDIA-SEQUENCE:\s*(\d+)", variant_text)
            if seq_m:
                seq = int(seq_m.group(1))
            out: list[str] = []
            idx = 0
            for raw in variant_text.splitlines():
                line = raw.strip()
                if not line:
                    continue
                if line.startswith("#"):
                    out.append(raw)
                    continue
                remote = urljoin(base_url, line)
                sequence = seq + idx
                self.segments[sequence] = remote
                out.append(f"{self.token}/seg/{sequence}.ts")
                idx += 1
            text = "\n".join(out) + "\n"
            if "#EXT-X-ENDLIST" in variant_text:
                self._vod_playlist = text
                self._vod_ready = True
            return text

    def segment_url(self, sequence: int) -> str:
        with self.lock:
            if self.closed:
                return ""
            return self.segments.get(int(sequence), "")

    def close(self) -> None:
        with self.lock:
            self.closed = True
            self.segments.clear()
            self._vod_playlist = ""
            self._vod_ready = False


class _ProxyHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        pass

    def do_HEAD(self) -> None:  # noqa: N802
        self._serve(head=True)

    def do_GET(self) -> None:  # noqa: N802
        self._serve(head=False)

    def _serve_hls(self, path: str, head: bool) -> None:
        if path.endswith(".m3u8") and path.startswith("/hls/"):
            token = path[len("/hls/"):-len(".m3u8")].strip("/")
            session: HlsSession | None = getattr(self.server, "hls_for", lambda _t: None)(token)
            if session is None:
                self.send_error(404)
                return
            try:
                body = session.render_playlist().encode("utf-8")
            except Exception:  # noqa: BLE001
                self.send_error(502)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            if not head:
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
            return
        match = re.match(r"^/hls/([^/]+)/seg/(\d+)\.ts$", path)
        if not match:
            self.send_error(404)
            return
        token, seq_text = match.group(1), match.group(2)
        session = getattr(self.server, "hls_for", lambda _t: None)(token)
        if session is None:
            self.send_error(404)
            return
        remote = session.segment_url(int(seq_text))
        if not remote:
            self.send_error(404)
            return
        try:
            resp = requests.get(
                remote, headers={"User-Agent": USER_AGENT}, timeout=(6.0, 30.0)
            )
            status_code = int(getattr(resp, "status_code", 0) or 0)
            if status_code not in (200, 206):
                self.send_error(502)
                return
            data = bytes(resp.content or b"")
            content_type = str(resp.headers.get("Content-Type") or "video/mp2t")
        except Exception:  # noqa: BLE001
            self.send_error(502)
            return
        if not data:
            self.send_error(502)
            return
        total = len(data)
        status = 200
        start, end = 0, total - 1
        range_spec = ""
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            range_spec = rng[6:].split(",", 1)[0].strip()
        if range_spec:
            try:
                a, _sep, b = range_spec.partition("-")
                if a == "":
                    n = int(b)
                    start = max(0, total - n)
                    end = total - 1
                else:
                    start = int(a)
                    end = int(b) if b else total - 1
                if start < 0 or start >= total or end < start:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{total}")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True
                    return
                end = min(end, total - 1)
                status = 206
            except ValueError:
                start, end, status = 0, total - 1, 200
        payload = data[start:end + 1]
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(payload)))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        if head:
            return
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _serve(self, head: bool) -> None:
        path = urlparse(self.path).path
        if path.startswith("/hls/"):
            self._serve_hls(path, head)
            return
        token = path.rsplit("/", 1)[-1]
        store: StreamStore | None = getattr(self.server, "store_for", lambda _t: None)(token)
        if store is None:
            self.send_error(404)
            return
        with store.cond:
            length = store.length
            content_type = store.content_type
        rng = self.headers.get("Range")
        range_spec = ""
        if rng and rng.startswith("bytes="):
            range_spec = rng[6:].split(",", 1)[0].strip()
        # Learn the total length from the first bounded chunk request if the
        # caller did not pass contentLength (Content-Range carries the total).
        if length <= 0:
            probe_start = 0
            if range_spec and not range_spec.startswith("-"):
                first = range_spec.split("-", 1)[0]
                if first.isdigit():
                    probe_start = int(first)
            try:
                store.read_chunk(probe_start // store.chunk_size)
            except (StreamError, StreamClosed):
                self.send_error(502)
                return
            with store.cond:
                length = store.length
        start, end = 0, (length - 1 if length > 0 else None)
        status = 200
        if range_spec:
            status = 206
            a, _sep, b = range_spec.partition("-")
            try:
                if a == "":
                    n = int(b)
                    if length > 0:
                        start = max(0, length - n)
                        end = length - 1
                    else:
                        start = 0
                else:
                    start = int(a)
                    end = int(b) if b else (length - 1 if length > 0 else None)
            except ValueError:
                self.send_error(416)
                return
        if length <= 0 and status == 206:
            # Length genuinely unknown upstream: fall back to an open stream.
            status = 200
            end = None
        if length > 0:
            end = min(end, length - 1) if end is not None else length - 1
            if start >= length:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{length}")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                return
        store.set_read_pos(start)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        if status == 206 and length > 0:
            self.send_header("Content-Range", f"bytes {start}-{end}/{length}")
        if length > 0:
            stop_at = end if end is not None else length - 1
            self.send_header("Content-Length", str(max(0, stop_at - start + 1)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        if head:
            return
        pos = start
        idx = pos // store.chunk_size
        try:
            while True:
                if length > 0 and pos >= length:
                    break
                if end is not None and pos > end:
                    break
                try:
                    chunk = store.read_chunk(idx)
                except (StreamError, StreamClosed):
                    break
                if not chunk:
                    break
                offset = pos - idx * store.chunk_size
                data = chunk[offset:]
                if end is not None:
                    data = data[: max(0, end - pos + 1)]
                if not data:
                    break
                # Write in small pieces so the prefetch window follows playback.
                view = memoryview(data)
                written = 0
                while written < len(view):
                    try:
                        n = self.wfile.write(view[written : written + 65536])
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        return
                    if not n:
                        return
                    written += n
                    store.set_read_pos(pos + written)
                pos += len(view)
                idx += 1
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


class _ProxyServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, owner):
        self.owner = owner
        super().__init__(addr, handler)

    def store_for(self, token: str) -> StreamStore | None:
        with self.owner.lock:
            return self.owner.stores.get(token)

    def hls_for(self, token: str) -> HlsSession | None:
        with self.owner.lock:
            return self.owner.hls_sessions.get(token)


class StreamProxyServer:
    """Tiny localhost HTTP server exposing chunk-cached remote streams."""

    def __init__(self, chunk_size: int = CHUNK_SIZE, prefetch_chunks: int = PREFETCH_CHUNKS) -> None:
        self.lock = threading.RLock()
        self.stores: dict[str, StreamStore] = {}
        self.hls_sessions: dict[str, HlsSession] = {}
        self._httpd: _ProxyServer | None = None
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()
        self.chunk_size = int(chunk_size)
        self.prefetch_chunks = int(prefetch_chunks)

    @property
    def port(self) -> int:
        self._ensure_started()
        assert self._httpd is not None
        return int(self._httpd.server_address[1])

    def _ensure_started(self) -> None:
        with self._start_lock:
            if self._httpd is not None:
                return
            httpd = _ProxyServer(("127.0.0.1", 0), _ProxyHandler, self)
            self._httpd = httpd
            self._thread = threading.Thread(
                target=httpd.serve_forever, kwargs={"poll_interval": 0.2},
                name="bm-stream-proxy", daemon=True,
            )
            self._thread.start()

    def add_stream(
        self,
        url: str,
        content_length: int = 0,
        content_type: str = "application/octet-stream",
    ) -> str:
        if not url or not url.startswith(("http://", "https://")):
            raise ValueError("stream url must be http(s)")
        self._ensure_started()
        token = secrets.token_urlsafe(12)
        store = StreamStore(
            url,
            content_length=content_length,
            content_type=content_type,
            chunk_size=self.chunk_size,
            prefetch_chunks=self.prefetch_chunks,
        )
        with self.lock:
            self.stores[token] = store
        return f"http://127.0.0.1:{self.port}/s/{token}"

    def add_hls(self, master_url: str) -> str:
        """Expose a remote HLS playlist through rewritten localhost URLs."""
        if not master_url or not master_url.startswith(("http://", "https://")):
            raise ValueError("hls url must be http(s)")
        self._ensure_started()
        token = secrets.token_urlsafe(12)
        session = HlsSession(token, master_url)
        with self.lock:
            self.hls_sessions[token] = session
        return f"http://127.0.0.1:{self.port}/hls/{token}.m3u8"

    def release_stream(self, local_url: str) -> None:
        path = urlparse(str(local_url or "")).path
        if path.startswith("/hls/"):
            rest = path[len("/hls/"):]
            token = rest.split("/", 1)[0]
            if token.endswith(".m3u8"):
                token = token[:-len(".m3u8")]
            with self.lock:
                session = self.hls_sessions.pop(token, None)
            if session is not None:
                session.close()
            return
        token = path.rsplit("/", 1)[-1]
        with self.lock:
            store = self.stores.pop(token, None)
        if store is not None:
            store.close()

    def release_all(self) -> None:
        with self.lock:
            stores = list(self.stores.values())
            sessions = list(self.hls_sessions.values())
            self.stores.clear()
            self.hls_sessions.clear()
        for store in stores:
            store.close()
        for session in sessions:
            session.close()

    def shutdown(self) -> None:
        self.release_all()
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:  # noqa: BLE001
                pass
            try:
                httpd.server_close()
            except Exception:  # noqa: BLE001
                pass
        self._thread = None
