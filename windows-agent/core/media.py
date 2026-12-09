"""Moving pictures for the sticker library: animated GIF and MP4, bounded and checked without a video decoder.

Stills keep their existing decoder (handnavigate.transfer.files.image_metadata, unchanged). A GIF is decoded
frame by frame with Pillow; an MP4 is checked structurally (ISO BMFF boxes that tile the whole file, `ftyp`
first, one `moov` with a video track, media data present, bounded size and duration), because the VM has no
ffmpeg. StickerDock's worker decodes the frames later with its own bounded clip reader.

Also here: the Pinterest pin-page reading that finds a pin's own GIF or MP4. Pinterest shows GIF and video pins
as still thumbnails in the search grid; the original GIF shares the thumbnail's hash, and a video pin's MP4 is
listed in the pin page's JSON (or in the page next to it, matched by the pin's own video hash).
"""
from __future__ import annotations

import json
import re
import struct
import warnings
from hashlib import sha256
from io import BytesIO
from urllib.parse import urlsplit

from PIL import Image, UnidentifiedImageError

from handnavigate.live.contracts import LiveError
from handnavigate.transfer.files import image_metadata

# StickerDock's worker refuses sources over 10 MB and trims clips to 3 s, so longer or larger files are waste.
MOTION_LIMITS = {'max_bytes': 10 * 1024 * 1024, 'max_seconds': 30, 'max_frames': 1500, 'max_side': 4096,
                 'min_width': 128, 'min_height': 128, 'max_decoded_pixels': 600_000_000}
MEDIA_SUFFIXES = ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.mp4')
VIDEO_CODECS = {b'avc1', b'avc3', b'hvc1', b'hev1', b'vp09', b'av01', b'mp4v'}
TOP_LEVEL = {b'ftyp', b'moov', b'mdat', b'free', b'skip', b'wide', b'uuid', b'udta', b'meta', b'pdin', b'sidx'}
CONTAINERS = {b'moov', b'trak', b'mdia', b'minf', b'stbl', b'edts', b'dinf'}


def sniff(data: bytes) -> str:
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return 'gif'
    if data[4:8] == b'ftyp':
        return 'mp4'
    return 'still'


def media_metadata(data: bytes, still_limits: dict, motion_limits: dict = MOTION_LIMITS) -> dict:
    """One validator for every collected file: stills as before, GIF and MP4 within the motion limits."""
    kind = sniff(data)
    if kind == 'gif':
        return gif_metadata(data, motion_limits)
    if kind == 'mp4':
        return mp4_metadata(data, motion_limits)
    meta = image_metadata(data, still_limits)
    frames = meta.get('frames') or 1  # an animated WebP keeps its frame count from the still decoder
    return {**meta, 'frames': frames, 'duration_ms': 0, 'animated': frames > 1}


def _common(data, fmt, mime, extension, width, height, frames, duration_ms, animated, **extra):
    return {'sha256': sha256(data).hexdigest(), 'bytes': len(data), 'format': fmt, 'mime': mime,
            'extension': extension, 'width': width, 'height': height, 'frames': frames,
            'duration_ms': duration_ms, 'animated': animated, **extra}


def _bounds(width, height, limits, label):
    if width < limits['min_width'] or height < limits['min_height']:
        raise LiveError(label + ' does not meet the minimum dimensions')
    if max(width, height) > limits['max_side']:
        raise LiveError(label + ' exceeds the maximum side length')


def gif_metadata(data: bytes, limits: dict = MOTION_LIMITS) -> dict:
    if not 1 <= len(data) <= limits['max_bytes']:
        raise LiveError('GIF bytes are empty or over the motion byte limit')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as image:
                if image.format != 'GIF':
                    raise LiveError('Not a GIF')
                width, height = image.size
                _bounds(width, height, limits, 'GIF')
                frames = getattr(image, 'n_frames', 1)
                if frames > limits['max_frames'] or frames * width * height > limits['max_decoded_pixels']:
                    raise LiveError('GIF has too many frames to decode within bounds')
                duration = 0
                for index in range(frames):
                    image.seek(index)
                    image.load()
                    step = int(image.info.get('duration') or 0)
                    duration += step if step >= 20 else 100  # what browsers show for 0-10 ms frames
    except LiveError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, EOFError,
            Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise LiveError('Downloaded content is not a valid bounded GIF') from None
    duration = duration if frames > 1 else 0
    if duration > limits['max_seconds'] * 1000:
        raise LiveError('GIF is longer than the motion duration limit')
    return _common(data, 'GIF', 'image/gif', '.gif', width, height, frames, duration, frames > 1)


def _boxes(data: bytes, start: int, end: int):
    """(type, payload_start, box_end) for each box in data[start:end]; the boxes must tile the range exactly."""
    out, i = [], start
    while i < end:
        if end - i < 8:
            raise LiveError('MP4 ends inside a box header')
        size, kind = struct.unpack('>I4s', data[i:i + 8])
        header = 8
        if size == 1:
            if end - i < 16:
                raise LiveError('MP4 ends inside a box header')
            size, header = struct.unpack('>Q', data[i + 8:i + 16])[0], 16
        elif size == 0:
            size = end - i
        if size < header or i + size > end:
            raise LiveError('MP4 box size is outside the file')
        out.append((kind, i + header, i + size))
        if len(out) > 5000:
            raise LiveError('MP4 has too many boxes')
        i += size
    return out


def _child(data, box, kind):
    for child in _boxes(data, box[1], box[2]):
        if child[0] == kind:
            return child
    return None


def _full(data, box, need, need_v1=None):
    """Version byte and body start of a full box, refusing a box shorter than its fields need."""
    if box is None or box[2] - box[1] < 4:
        raise LiveError('MP4 header box is missing or short')
    version = data[box[1]]
    if box[2] - box[1] < (need_v1 if version == 1 and need_v1 else need):
        raise LiveError('MP4 header box is missing or short')
    return version, box[1] + 4


def mp4_metadata(data: bytes, limits: dict = MOTION_LIMITS) -> dict:
    if not 1 <= len(data) <= limits['max_bytes']:
        raise LiveError('MP4 bytes are empty or over the motion byte limit')
    top = _boxes(data, 0, len(data))
    if not top or top[0][0] != b'ftyp' or top[0][2] - top[0][1] < 8:
        raise LiveError('MP4 does not start with a file type box')
    kinds = [box[0] for box in top]
    if any(kind not in TOP_LEVEL for kind in kinds):
        raise LiveError('Fragmented or unknown MP4 layout is not accepted')
    if kinds.count(b'moov') != 1 or not any(box[0] == b'mdat' and box[2] > box[1] for box in top):
        raise LiveError('MP4 needs one movie header and media data')
    moov = top[kinds.index(b'moov')]
    version, at = _full(data, _child(data, moov, b'mvhd'), 20, 32)
    if version == 1:
        timescale, duration = struct.unpack('>IQ', data[at + 16:at + 28])
    else:
        timescale, duration = struct.unpack('>II', data[at + 8:at + 16])
    if not timescale or not duration:
        raise LiveError('MP4 has no duration')
    duration_ms = duration * 1000 // timescale
    if not 0 < duration_ms <= limits['max_seconds'] * 1000:
        raise LiveError('MP4 is longer than the motion duration limit')
    video = None
    for trak in (box for box in _boxes(data, moov[1], moov[2]) if box[0] == b'trak'):
        mdia = _child(data, trak, b'mdia')
        if mdia is None:
            continue
        _, hdlr = _full(data, _child(data, mdia, b'hdlr'), 12)
        if data[hdlr + 4:hdlr + 8] != b'vide':
            continue
        version, at = _full(data, _child(data, trak, b'tkhd'), 84, 96)
        offset = at + (32 if version == 1 else 20) + 52  # times, ids and duration, then layer..matrix
        width, height = (value >> 16 for value in struct.unpack('>II', data[offset:offset + 8]))
        stbl = _child(data, _child(data, mdia, b'minf') or (0, 0, 0), b'stbl')
        stsd = _child(data, stbl, b'stsd') if stbl else None
        _, entries = _full(data, stsd, 16)
        codec = data[entries + 8:entries + 12]
        video = (width, height, codec)
        break
    if video is None:
        raise LiveError('MP4 has no video track')
    width, height, codec = video
    if codec not in VIDEO_CODECS:
        raise LiveError('MP4 video codec is not accepted')
    _bounds(width, height, limits, 'MP4')
    # Frames are counted by StickerDock's decoder; a structurally valid MP4 with a duration is moving.
    return _common(data, 'MP4', 'video/mp4', '.mp4', width, height, None, duration_ms, True,
                   codec=codec.decode('ascii'))


# ---------------------------------------------------------------- Pinterest pins
GRID_IMAGE = re.compile(r'^(https?://[^/]+)/(?:\d+x\d*|originals)/([0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{32})'
                        r'\.(?:jpe?g|png|webp|gif)$')
SCRIPT = re.compile(r'<script\b([^>]*)>(.*?)</script>', re.S | re.I)
VIDEO_URL = re.compile(r'https?://[A-Za-z0-9.:-]+/videos/[A-Za-z0-9_./-]+?\.(?:mp4|m3u8)')
VIDEO_HASH = re.compile(r'/([0-9a-f]{32})(?:_[A-Za-z0-9]+)?\.(?:mp4|m3u8)$')
PIN_ID = re.compile(r'^\d{1,25}$')
MAX_WALK = 2_000_000


def original_gif_url(grid_url: str) -> str | None:
    """A GIF pin's original lives beside its grid thumbnail: same hash, /originals/, .gif."""
    match = GRID_IMAGE.match(grid_url.split('?')[0])
    return f'{match.group(1)}/originals/{match.group(2)}.gif' if match else None


def _walk(value):
    stack, steps = [value], 0
    while stack:
        steps += 1
        if steps > MAX_WALK:
            raise LiveError('Pin page data is too large to read')
        item = stack.pop()
        if isinstance(item, dict):
            yield item
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)


def pin_nodes(html: str, pin: str) -> list[dict]:
    """The page's own records for this pin (Redux `id` or Relay `entityId`), never a related pin's."""
    if not PIN_ID.fullmatch(pin):
        raise LiveError('Invalid pin id')
    nodes = []
    for match in SCRIPT.finditer(html):
        if 'application/json' not in match.group(1).lower() or pin not in match.group(2):
            continue
        try:
            data = json.loads(match.group(2))
        except ValueError:
            continue
        nodes += [node for node in _walk(data) if str(node.get('id')) == pin or str(node.get('entityId')) == pin]
        if len(nodes) > 20:
            break
    return nodes


def _rank(url):
    # About 720 px is plenty for a 512 px sticker; larger renditions only cost bytes.
    return (0 if ('/720p/' in url or '_720w.' in url) else 1, url)


def pin_media(html: str, pin: str, media_origins, gif_origins) -> list[dict]:
    """This pin's moving files, best first: its original GIF, then its MP4 renditions (never HLS)."""
    gifs, videos, hashes, durations = [], {}, set(), {}
    for node in pin_nodes(html, pin):
        for entry in _walk(node):
            url = entry.get('url')
            if not isinstance(url, str):
                continue
            parts = urlsplit(url)
            origin = f'{parts.scheme}://{parts.netloc}'
            if (url.endswith('.gif') and '/originals/' in url and origin in gif_origins and url not in gifs):
                gifs.append(url)
            found = VIDEO_HASH.search(url) if VIDEO_URL.fullmatch(url) and origin in media_origins else None
            if found:
                hashes.add(found.group(1))
                if isinstance(entry.get('duration'), (int, float)) and entry['duration'] > 0:
                    durations[found.group(1)] = int(entry['duration'])
                if url.endswith('.mp4'):
                    videos[url] = found.group(1)
    if hashes:
        # Some pages list the MP4 in a sibling Relay record; accept it only when it carries this pin's video hash.
        flat = html.replace('\\u002F', '/').replace('\\/', '/')
        for url in VIDEO_URL.findall(flat):
            found = VIDEO_HASH.search(url)
            parts = urlsplit(url)
            if (url.endswith('.mp4') and found and found.group(1) in hashes
                    and f'{parts.scheme}://{parts.netloc}' in media_origins):
                videos.setdefault(url, found.group(1))
    out = [{'url': url, 'kind': 'gif'} for url in gifs[:2]]
    out += [{'url': url, 'kind': 'video', 'duration_ms': durations.get(videos[url])}
            for url in sorted(videos, key=_rank)[:3]]
    return out
