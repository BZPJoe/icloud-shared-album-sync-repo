"""Exercise incremental sync with temporary local media and synthetic Apple listings."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from test_sync import sync


class RetentionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = dict(timeout=40, minimum_file_size_kb=0, minimum_long_edge=0,
                           keep_days=0, max_files=500, mirror_missing=True)
        self.album = dict(name='Synthetic Album', shared_url='synthetic')
        self.downloaded = []
        self.remote = []
        self.now = datetime.now(timezone.utc)

    def item(self, n, filename=None, size=4):
        return sync.RemoteItem(f'guid-{n:06}', filename or f'photo-{n:06}.jpg',
                               'https://example.test/asset', 'image',
                               (self.now - timedelta(minutes=n)).isoformat(),
                               2000, 1500, size, '', '')

    def download(self, session, item, target, timeout, minimum_bytes):
        self.downloaded.append(item.guid)
        target.write_bytes(b'x' * item.expected_size)
        return item.expected_size

    def run_sync(self):
        self.downloaded.clear()
        with patch.object(sync, 'destination_for', return_value=(self.root, '/local/test', self.root)), \
             patch.object(sync.ICloudClient, 'list_album', return_value=self.remote), \
             patch.object(sync, 'download_item', side_effect=self.download):
            result, _ = sync.sync_album(self.album, self.config)
        self.assertEqual(result.status, 'ok', result.error)
        return json.loads((self.root / 'index.json').read_text())['items']

    def test_large_album_never_downloads_beyond_limit(self):
        self.remote = [self.item(i) for i in range(1000)]
        first = self.run_sync()
        self.assertEqual(len(self.downloaded), 500)
        self.assertEqual(len(first), 500)
        self.remote.reverse()
        second = self.run_sync()
        self.assertEqual(self.downloaded, [])
        self.assertEqual(first, second)
        self.assertEqual(len(list(self.root.glob('*.jpg'))), 501)  # latest.jpg excluded
        self.assertEqual([i['guid'] for i in first], [self.item(i).guid for i in range(500)])

    def test_new_photo_replaces_oldest_one_and_limit_change_backfills(self):
        self.remote = [self.item(i) for i in range(5)]
        self.config['max_files'] = 2
        before = self.run_sync()
        self.remote.append(self.item(-1))
        after = self.run_sync()
        self.assertEqual(self.downloaded, [self.item(-1).guid])
        self.assertEqual([x['guid'] for x in after], [self.item(-1).guid, before[0]['guid']])
        self.config['max_files'] = 0
        self.assertEqual(len(self.run_sync()), 6)
        self.assertEqual(len(self.downloaded), 4)

    def test_age_expired_item_does_not_return_until_age_limit_disabled(self):
        self.remote = [self.item(0)]
        self.config.update(keep_days=1, max_files=0)
        item = self.run_sync()[0]
        target = self.root / item['filename']
        old = (self.now - timedelta(days=2)).timestamp()
        os.utime(target, (old, old))
        self.assertEqual(self.run_sync(), [])
        self.assertFalse(target.exists())
        self.assertEqual(self.run_sync(), [])
        self.assertEqual(self.downloaded, [])
        self.config['keep_days'] = 0
        self.assertEqual(len(self.run_sync()), 1)
        self.assertEqual(self.downloaded, [item['guid']])

    def test_mirror_off_keeps_unlisted_media_within_remaining_capacity(self):
        self.config.update(mirror_missing=False, max_files=2)
        self.remote = [self.item(0)]
        (self.root / 'unlisted.jpg').write_bytes(b'keep')
        (self.root / 'extra.jpg').write_bytes(b'old')
        old = (self.now - timedelta(days=2)).timestamp()
        os.utime(self.root / 'extra.jpg', (old, old))
        self.assertEqual(len(self.run_sync()), 1)
        self.assertTrue((self.root / 'unlisted.jpg').exists())
        self.assertFalse((self.root / 'extra.jpg').exists())
        self.assertEqual(len(self.run_sync()), 1)
        self.assertEqual(self.downloaded, [])

    def test_same_name_preserves_previous_retained_path_and_new_file(self):
        self.config['max_files'] = 1
        old = self.item(1, 'same.jpg')
        self.remote = [old]
        original = self.run_sync()[0]
        newer = self.item(0, 'same.jpg', size=4)
        self.remote = [newer, old]
        self.config['max_files'] = 2
        items = self.run_sync()
        self.assertEqual(self.downloaded, [newer.guid])
        paths = {i['guid']: i['filename'] for i in items}
        self.assertEqual(paths[old.guid], original['filename'])
        self.assertNotEqual(paths[old.guid], paths[newer.guid])
        self.run_sync()
        self.assertEqual(self.downloaded, [])

    def test_same_name_replacement_does_not_reuse_different_guids_bytes(self):
        self.remote = [self.item(0, 'same.jpg')]
        old = self.run_sync()[0]
        newer = self.item(1, 'same.jpg')
        self.remote = [newer]
        first = self.run_sync()
        self.assertEqual(self.downloaded, [newer.guid])
        self.assertNotEqual(old['filename'], first[0]['filename'])
        self.assertFalse((self.root / old['filename']).exists())
        self.run_sync()
        self.assertEqual(self.downloaded, [])

    def test_failed_new_download_keeps_previous_index_and_retained_media(self):
        self.config['max_files'] = 1
        self.remote = [self.item(1)]
        old = self.run_sync()[0]
        snapshot = {name: (self.root / name).read_bytes() for name in
                    ['index.json', 'latest.jpg', old['filename'], '.icloud_album_retention.json']}
        self.remote.append(self.item(0))
        with patch.object(sync, 'destination_for', return_value=(self.root, '/local/test', self.root)), \
             patch.object(sync.ICloudClient, 'list_album', return_value=self.remote), \
             patch.object(sync, 'download_item', side_effect=sync.SyncError('synthetic error')):
            result, _ = sync.sync_album(self.album, self.config)
        self.assertEqual(result.status, 'error')
        for filename, contents in snapshot.items():
            self.assertEqual((self.root / filename).read_bytes(), contents)

    def test_unlimited_album_preserves_index_paths_and_status(self):
        self.config['max_files'] = 0
        self.remote = [self.item(i) for i in range(10)]
        first = self.run_sync()
        self.assertEqual(len(first), 10)
        self.assertTrue(all(x['path'] == '/local/test/' + x['filename'] for x in first))
        status = json.loads((self.root / '.icloud_album_sync.json').read_text())
        self.assertEqual(status['downloaded_items'], 10)
        self.assertEqual(first, self.run_sync())
        self.assertEqual(self.downloaded, [])
        status = json.loads((self.root / '.icloud_album_sync.json').read_text())
        self.assertEqual(status['downloaded_items'], 0)
        self.assertEqual(status['remote_items'], 10)


if __name__ == '__main__':
    unittest.main()
