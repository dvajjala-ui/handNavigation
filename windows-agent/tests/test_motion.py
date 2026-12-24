"""Moving pictures: GIF/MP4 validation, Pinterest pin reading, and the collector's motion path in real Chromium."""
import hashlib
import io
import json
import struct
import sys
import tempfile
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent), str(ROOT / 'tools')]
from collect_pinterest import verified_inventory
from core.browser import LIMITS, MAX_FAILURES_IN_A_ROW, Browser
from core.collections import BUCKET_MIMES, CollectionDB
from core.media import (MOTION_LIMITS, gif_metadata, media_metadata, mp4_metadata, original_gif_url,
                        pin_media)
from core.models import Permissions, Plan
from core.policy import Policy
from core.sources import SOURCES, wants_motion
from handnavigate.live.contracts import LiveError


def png(color, size=(180, 180)):
    out = io.BytesIO()
    Image.new('RGB', size, color).save(out, format='PNG')
    return out.getvalue()


def gif(frames=3, size=(160, 160), duration=100):
    pictures = [Image.new('RGB', size, (40 * i % 255, 90, 200 - 30 * i % 200)) for i in range(frames)]
    out = io.BytesIO()
    pictures[0].save(out, format='GIF', save_all=frames > 1, append_images=pictures[1:], duration=duration, loop=0)
    return out.getvalue()


def box(kind, payload):
    return struct.pack('>I', 8 + len(payload)) + kind + payload


def full(kind, version, payload):
    return box(kind, bytes([version, 0, 0, 0]) + payload)


def mp4(width=320, height=240, millis=2000, handler=b'vide', codec=b'avc1', version=0, tail=b'', top=None):
    """A minimal, structurally complete MP4 (ftyp, moov with one track, mdat)."""
    if version == 1:
        mvhd = full(b'mvhd', 1, struct.pack('>QQIQ', 0, 0, 1000, millis) + b'\0' * 80)
    else:
        mvhd = full(b'mvhd', 0, struct.pack('>IIII', 0, 0, 1000, millis) + b'\0' * 80)
    tkhd = full(b'tkhd', 0, struct.pack('>IIIII', 0, 0, 1, 0, millis) + b'\0' * 52
                + struct.pack('>II', width << 16, height << 16))
    hdlr = full(b'hdlr', 0, b'\0' * 4 + handler + b'\0' * 12 + b'track\0')
    stsd = full(b'stsd', 0, struct.pack('>I', 1) + struct.pack('>I4s', 86, codec) + b'\0' * 78)
    trak = box(b'trak', tkhd + box(b'mdia', hdlr + box(b'minf', box(b'stbl', stsd))))
    boxes = top if top is not None else [box(b'ftyp', b'isom\0\0\0\x01isomavc1'), box(b'moov', mvhd + trak),
                                         box(b'mdat', b'\x01' * 64)]
    return b''.join(boxes) + tail


class MediaValidationTests(unittest.TestCase):
    def test_animated_gif_is_measured_frame_by_frame(self):
        meta = media_metadata(gif(4, duration=120), LIMITS)
        self.assertEqual((meta['mime'], meta['extension'], meta['frames'], meta['duration_ms']), ('image/gif', '.gif', 4, 480))
        self.assertTrue(meta['animated'])
        self.assertFalse(gif_metadata(gif(1))['animated'])

    def test_gif_outside_bounds_or_broken_is_refused(self):
        for data, reason in ((gif(3, size=(64, 64)), 'minimum'), (gif(4, duration=10000), 'longer'),
                             (gif(3)[:-200], 'valid bounded GIF')):
            with self.subTest(reason=reason), self.assertRaisesRegex(LiveError, reason):
                media_metadata(data, LIMITS)
        limits = {**MOTION_LIMITS, 'max_bytes': 100}
        with self.assertRaisesRegex(LiveError, 'byte limit'):
            gif_metadata(gif(3), limits)

    def test_mp4_structure_gives_size_duration_and_codec(self):
        for version in (0, 1):
            with self.subTest(version=version):
                meta = media_metadata(mp4(720, 1280, 7663, version=version), LIMITS)
                self.assertEqual((meta['mime'], meta['extension'], meta['width'], meta['height'], meta['duration_ms'],
                                  meta['codec']), ('video/mp4', '.mp4', 720, 1280, 7663, 'avc1'))
                self.assertTrue(meta['animated'])

    def test_mp4_that_is_not_a_bounded_video_is_refused(self):
        heic = box(b'ftyp', b'heic\0\0\0\0mif1heic') + box(b'meta', b'\0' * 40) + box(b'mdat', b'\0' * 30)
        fragmented = [box(b'ftyp', b'isom\0\0\0\x01isom'), box(b'moov', b''), box(b'moof', b'\0' * 8), box(b'mdat', b'\0' * 9)]
        cases = {'no video track': mp4(handler=b'soun'), 'longer': mp4(millis=31000), 'codec': mp4(codec=b'jpeg'),
                 'minimum': mp4(100, 90), 'outside the file': mp4(tail=b'\0\0\0\x40junk'),
                 'header': mp4(tail=b'\0\0'), 'one movie header': heic, 'Fragmented': mp4(top=fragmented)}
        for reason, data in cases.items():
            with self.subTest(reason=reason), self.assertRaisesRegex(LiveError, reason):
                mp4_metadata(data)
        with self.assertRaisesRegex(LiveError, 'byte limit'):
            mp4_metadata(mp4(), {**MOTION_LIMITS, 'max_bytes': 50})

    def test_stills_keep_their_existing_decoder(self):
        meta = media_metadata(png('red'), LIMITS)
        self.assertEqual((meta['mime'], meta['animated'], meta['frames']), ('image/png', False, 1))
        with self.assertRaisesRegex(LiveError, 'not a valid bounded image'):
            media_metadata(b'<html>not an image</html>', LIMITS)


HASH_V = 'a' * 32
HASH_R = 'b' * 32


def pin_page(media, pin='222', related='999', escaped=True):
    redux = {'initialReduxState': {'pins': {
        pin: {'id': pin, 'story_pin_data': {'pages': [{'blocks': [{'video': {'video_list': {'V_HLSV3_MOBILE': {
            'url': f'{media}/videos/iht/hls/aa/bb/cc/{HASH_V}.m3u8', 'duration': 2000, 'width': 320, 'height': 240}}}}]}]}},
        related: {'id': related, 'videos': {'video_list': {'V_720P': {'url': f'{media}/videos/mc/720p/aa/bb/cc/{HASH_R}.mp4'}}}}}}}
    relay = json.dumps({'videoList720P': {'v720P': {'url': f'{media}/videos/iht/expMp4/aa/bb/cc/{HASH_V}_720w.mp4'}}})
    if escaped:
        relay = relay.replace('/', '\\/')
    return ('<html><script id="__PWS_INITIAL_PROPS__" type="application/json">' + json.dumps(redux) + '</script>'
            '<script data-relay-response="true" type="application/json">' + relay + '</script></html>')


class PinterestPinTests(unittest.TestCase):
    MEDIA = 'https://v1.pinimg.com'

    def test_gif_original_sits_beside_its_thumbnail(self):
        thumb = 'https://i.pinimg.com/236x/05/b2/f9/05b2f92045f3afe05fc828ee11ed1fd1.jpg'
        self.assertEqual(original_gif_url(thumb), 'https://i.pinimg.com/originals/05/b2/f9/05b2f92045f3afe05fc828ee11ed1fd1.gif')
        self.assertEqual(original_gif_url(thumb.replace('236x', '736x')), original_gif_url(thumb))
        for url in ('https://i.pinimg.com/videos/thumbnails/originals/04/75/73/x.0000000.jpg', 'https://i.pinimg.com/236x/a.jpg'):
            self.assertIsNone(original_gif_url(url))

    def test_video_pin_takes_its_own_mp4_never_a_related_pins(self):
        found = pin_media(pin_page(self.MEDIA), '222', [self.MEDIA], ['https://i.pinimg.com'])
        self.assertEqual(found, [{'url': f'{self.MEDIA}/videos/iht/expMp4/aa/bb/cc/{HASH_V}_720w.mp4',
                                  'kind': 'video', 'duration_ms': 2000}])
        self.assertEqual(pin_media(pin_page(self.MEDIA), '999', [self.MEDIA], [])[0]['url'],
                         f'{self.MEDIA}/videos/mc/720p/aa/bb/cc/{HASH_R}.mp4')
        # A media host that is not allowed contributes nothing.
        self.assertEqual(pin_media(pin_page('https://evil.test'), '222', [self.MEDIA], []), [])

    def test_gif_pin_lists_its_original_and_unknown_pins_list_nothing(self):
        page = ('<script id="__PWS_INITIAL_PROPS__" type="application/json">'
                + json.dumps({'pins': {'377': {'id': '377', 'images': {'orig': {
                    'url': 'https://i.pinimg.com/originals/05/b2/f9/05b2f92045f3afe05fc828ee11ed1fd1.gif'}}}}}) + '</script>')
        self.assertEqual(pin_media(page, '377', [self.MEDIA], ['https://i.pinimg.com']),
                         [{'url': 'https://i.pinimg.com/originals/05/b2/f9/05b2f92045f3afe05fc828ee11ed1fd1.gif', 'kind': 'gif'}])
        self.assertEqual(pin_media(page, '378', [self.MEDIA], ['https://i.pinimg.com']), [])
        with self.assertRaises(LiveError):
            pin_media(page, '../377', [self.MEDIA], [])

    def test_only_gif_topics_ask_for_motion_and_only_pinterest_serves_it(self):
        self.assertTrue(wants_motion('pinterest', 'Movie and Bollywood GIFs'))
        self.assertTrue(wants_motion('pinterest', 'x', 'https://in.pinterest.com/search/pins/?q=funny%20gif'))
        self.assertFalse(wants_motion('pinterest', 'Old movie memes', 'https://in.pinterest.com/search/pins/?q=memes'))
        self.assertFalse(wants_motion('reddit', 'reaction_gifs'))
        self.assertEqual(SOURCES['pinterest']['media_origins'], ['https://v1.pinimg.com'])

    def test_result_folder_accepts_verified_gif_and_mp4(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); items = []
            for name, data in (('a.gif', gif(3)), ('b.mp4', mp4()), ('c.png', png('red'))):
                (root / name).write_bytes(data)
                items.append({**media_metadata(data, LIMITS), 'file': str(root / name)})
            self.assertTrue(verified_inventory(root, items, 3))


class BucketTests(unittest.TestCase):
    def handle(self, allowed):
        db = CollectionDB.__new__(CollectionDB); db.values = {}; db.calls = []

        def storage(method, path, data=None, content_type=None, allow=None):
            db.calls.append((method, path, json.loads(data) if data else None))
            return 200, json.dumps({'public': False, 'allowed_mime_types': allowed, 'file_size_limit': 26214400}).encode()
        db.storage = storage
        return db

    def test_existing_bucket_gains_gif_and_mp4_and_stays_private(self):
        db = self.handle(['image/jpeg', 'image/png', 'image/webp'])
        db.ensure_bucket()
        put = [call for call in db.calls if call[0] == 'PUT']
        self.assertEqual(len(put), 1)
        self.assertEqual(put[0][2]['allowed_mime_types'], sorted(BUCKET_MIMES))
        self.assertIs(put[0][2]['public'], False)
        db = self.handle(BUCKET_MIMES + ['image/avif'])
        db.ensure_bucket()
        self.assertFalse([call for call in db.calls if call[0] == 'PUT'])

    def test_migration_only_widens_the_mime_check(self):
        sql = (ROOT / 'migrations' / '005_motion_media.sql').read_text(encoding='utf-8')
        for mime in ('image/jpeg', 'image/png', 'image/webp', 'image/gif', 'video/mp4'):
            self.assertIn("'" + mime + "'", sql)
        self.assertIn('drop constraint if exists collected_images_mime_type_check', sql)


class ClearedCopyTests(unittest.TestCase):
    """The bucket's copy may be cleared once the sticker queue holds the same picture in `sources`."""

    def read(self, stored):
        data = png('red'); sha = hashlib.sha256(data).hexdigest()
        row = {'storage_path': f'pinterest/memes/{sha}.png', 'sha256': sha, 'mime_type': 'image/png'}
        db = CollectionDB.__new__(CollectionDB); asked = []

        class Connection:
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def execute(self, *_): return self
            def fetchone(self): return row

        def storage(method, path, data_=None, content_type=None, allow=None):
            asked.append(path)
            if 'handnavigate-images' in path and stored == 'cleared': return 400, b'Object not found'
            return 200, b'other' if stored == 'changed' else data
        db.connect = Connection; db.storage = storage
        return db.image_bytes(str(uuid.uuid4())), asked, data, sha

    def test_own_copy_first_then_the_queues_copy(self):
        found, asked, data, _ = self.read('kept')
        self.assertEqual((found, len(asked)), ((data, 'image/png'), 1))
        found, asked, data, sha = self.read('cleared')
        self.assertEqual(found, (data, 'image/png'))
        self.assertEqual(asked[-1], f'object/authenticated/sources/pinterest/{sha[:2]}/{sha}.png')

    def test_a_changed_picture_is_still_refused(self):
        with self.assertRaises(RuntimeError): self.read('changed')


class MotionCollectionTests(unittest.TestCase):
    """The real collector loop in local Chromium: GIF pin, video pin, still, broken still, and a GIF pin without one."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.media_hits = []
        owner = self
        hashes = {name: (name * 32)[:32] for name in 'acdef'}
        self.thumbs = {'a': png('red'), 'b': png('green'), 'c': png('blue'), 'e': png('yellow'), 'f': png('purple')}
        self.gif = gif(5); self.mp4 = mp4(320, 240, 2000)

        def card(pin, kind, thumb, extra=''):
            mark = {'gif': 'pincard-gif-with-link', 'video': 'pincard-storyPin-without-link', 'still': 'pincard-image-without-link'}[kind]
            return (f'<div data-grid-item="true"><div data-test-id="{mark}"><a href="/pin/{pin}/">'
                    f'<img src="{thumb}" width="180" height="180"></a>{extra}</div></div>')

        class Media(BaseHTTPRequestHandler):
            def log_message(self, *_): pass

            def do_GET(self):
                owner.media_hits.append(self.path)
                if self.path.endswith(f'/{HASH_V}_720w.mp4'):
                    self.send_response(200); self.send_header('Content-Type', 'video/mp4'); self.end_headers()
                    self.wfile.write(owner.mp4); return
                self.send_response(404); self.end_headers()

        class Site(BaseHTTPRequestHandler):
            def log_message(self, *_): pass

            def send(self, body, kind='text/html', status=200):
                self.send_response(status); self.send_header('Content-Type', kind); self.end_headers()
                self.wfile.write(body if isinstance(body, bytes) else body.encode())

            def do_GET(self):
                path = self.path
                if path == '/grid':
                    video = f'<video src="{owner.media}/videos/iht/hls/aa/bb/cc/{HASH_V}.m3u8" muted autoplay></video>'
                    self.send('<html><body>' + card(111, 'gif', f'/236x/aa/aa/aa/{hashes["a"]}.jpg')
                              + card(222, 'video', f'/474x/bb/bb/bb/{"b" * 32}.jpg', video)
                              + card(333, 'still', f'/236x/cc/cc/cc/{hashes["c"]}.jpg')
                              + card(444, 'still', f'/236x/dd/dd/dd/{hashes["d"]}.jpg')
                              + card(555, 'gif', f'/236x/ee/ee/ee/{hashes["e"]}.jpg')
                              + card(666, 'still', f'/236x/ff/ff/ff/{hashes["f"]}.jpg') + '</body></html>')
                elif path == '/ranked':
                    def sized(key, pair):
                        return (f'<img src="/236x/{pair}/{hashes[key]}.jpg" width="180" height="180" srcset="/236x/{pair}/'
                                f'{hashes[key]}.jpg 1x, /originals/{pair}/{hashes[key]}.{"gif" if key == "a" else "jpg"} 4x">')
                    self.send('<html><body><div data-grid-item="true"><div data-test-id="pincard-gif-with-link">'
                              f'<a href="/pin/811/">{sized("a", "aa/aa/aa")}</a></div></div><div data-grid-item="true">'
                              f'<a href="/pin/812/">{sized("c", "cc/cc/cc")}</a></div></body></html>')
                elif path == '/broken':
                    self.send('<html><body>' + ''.join(card(700 + i, 'still', f'/236x/00/00/00/{i:032x}.jpg') for i in range(10)) + '</body></html>')
                elif path == f'/originals/aa/aa/aa/{hashes["a"]}.gif':
                    self.send(owner.gif, 'image/gif')
                elif path.startswith('/originals/'):
                    self.send(b'forbidden', 'text/plain', 403)
                elif path == '/pin/222/':
                    self.send(pin_page(owner.media))
                elif path.startswith('/pin/'):
                    self.send('<html><script id="__PWS_INITIAL_PROPS__" type="application/json">{}</script></html>')
                elif path.startswith(('/236x/', '/474x/')):
                    key = path.rsplit('/', 1)[1][0]
                    if key in owner.thumbs:
                        self.send(owner.thumbs[key], 'image/png')
                    else:
                        self.send(b'<html>not an image</html>', 'image/jpeg')
                else:
                    self.send(b'missing', 'text/plain', 404)

        self.site = ThreadingHTTPServer(('127.0.0.1', 0), Site)
        self.media_server = ThreadingHTTPServer(('127.0.0.1', 0), Media)
        for server in (self.site, self.media_server):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(lambda s=server: (s.shutdown(), s.server_close()))
        self.origin = 'http://127.0.0.1:' + str(self.site.server_port)
        self.media = 'http://127.0.0.1:' + str(self.media_server.server_port)
        self.policy = Policy(Permissions(browser_origins=[self.origin], image_origins=[self.origin]))

    def run_collect(self, path, count, motion):
        folder = Path(self.temp.name) / ('out-' + path.strip('/') + str(motion))
        plan = Plan(name='Motion test', instruction='Collect', kind='images', start_url=self.origin + path,
                    image_selector=SOURCES['pinterest']['image_selector'], max_items=count)
        recorded = []
        with Browser(Path(self.temp.name) / ('profile' + str(motion)), self.policy, threading.Event(), headless=True,
                     channel='', media_origins=[self.media]) as browser:
            items = browser.collect(plan, folder, set(), recorded.append, motion=motion)
            return items, recorded, browser

    def test_motion_brings_gif_and_mp4_and_keeps_stills(self):
        items, recorded, browser = self.run_collect('/grid', 5, True)
        self.assertEqual(items, recorded)
        self.assertEqual([(i['pin_id'], i['kind'], i['mime']) for i in items],
                         [('111', 'gif', 'image/gif'), ('222', 'video', 'video/mp4'), ('333', 'still', 'image/png'),
                          ('555', 'still', 'image/png'), ('666', 'still', 'image/png')])
        gif_item, video_item = items[0], items[1]
        self.assertEqual((gif_item['rendition'], gif_item['frames']), ('original', 5))
        self.assertTrue(gif_item['source'].endswith('/originals/aa/aa/aa/' + 'a' * 32 + '.gif'))
        self.assertTrue(gif_item['preview'].endswith('.jpg'))
        self.assertEqual((video_item['source'], video_item['duration_ms']),
                         (f'{self.media}/videos/iht/expMp4/aa/bb/cc/{HASH_V}_720w.mp4', 2000))
        for item in items:
            self.assertEqual(Path(item['file']).suffix, item['extension'])
            self.assertEqual(media_metadata(Path(item['file']).read_bytes(), LIMITS)['sha256'], item['sha256'])
        # The broken still and the GIF pin without a readable GIF are noted, not fatal.
        reasons = ' '.join(s['url'] + ' ' + s['reason'] for s in browser.skipped)
        self.assertIn('/dd/dd/dd/', reasons); self.assertIn('/originals/ee/ee/ee/', reasons)
        # The page never streamed the grid video: only the collector's own MP4 read reached the media host.
        self.assertEqual(self.media_hits, [f'/videos/iht/expMp4/aa/bb/cc/{HASH_V}_720w.mp4'])
        self.assertTrue(any(r['url'].endswith('.m3u8') for r in browser.blocked_requests))

    def test_without_motion_every_pin_stays_a_still(self):
        items, _, _ = self.run_collect('/grid', 5, False)
        self.assertEqual([(i['pin_id'], i['kind'], i['mime']) for i in items],
                         [(pin, 'still', 'image/png') for pin in ('111', '222', '333', '555', '666')])
        self.assertEqual(self.media_hits, [])

    def test_largest_rendition_brings_a_gif_pins_gif_on_any_topic_and_falls_back(self):
        items, _, browser = self.run_collect('/ranked', 2, False)
        self.assertEqual([(i['pin_id'], i['kind'], i['mime'], i.get('rendition')) for i in items],
                         [('811', 'gif', 'image/gif', 'original'), ('812', 'still', 'image/png', None)])
        # The still's 4x original could not be read, so its displayed rendition was kept and the miss noted.
        self.assertTrue(items[1]['source'].endswith('/236x/cc/cc/cc/' + 'c' * 32 + '.jpg'))
        self.assertIn('/originals/cc/cc/cc/', ' '.join(s['url'] for s in browser.skipped))

    def test_a_run_of_failures_still_ends_the_batch(self):
        with self.assertRaisesRegex(LiveError, 'not a valid bounded image'):
            self.run_collect('/broken', 5, True)
        self.assertEqual(MAX_FAILURES_IN_A_ROW, 8)


if __name__ == '__main__':
    unittest.main()
