import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import reader_versions

RELEASES = {
    'current': {'commit': 'latest', 'release_record': 'release', 'marker_sha256': 'pin',
                'release_date': '2026-10-31'},
    'archival': {'commit': 'older', 'release_date': '2026-10-04'},
}


class ReaderVersionsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.route = 'stories/S001-fixture.html'
        self.alt = 'stories/S001-fixture-alternative.html'
        self.no_comparison = 'stories/S002-no-comparison.html'

    def release(self, dest, text, picture):
        dest.mkdir()
        (dest/'stories').mkdir()
        (dest/'images').mkdir()
        (dest/'index.html').write_text('<body data-pages="old">')
        files = {}
        image = f'images/{picture}.webp'
        (dest/image).write_bytes(picture.encode())
        files[image] = hashlib.sha256(picture.encode()).hexdigest()
        for route, sid, prose in [
            (self.route, 'S001', f'<p>{text}</p><figure><img src="../{image}"></figure>'),
            (self.alt, 'S001-alternative', f'<p>{text} (alternate)</p>'),
            (self.no_comparison, 'S002', '<p>Same release body.</p>'),
        ]:
            body = (f'<title>Fixture</title><body data-story="{sid}" data-title="Fixture" data-page="{route}">'
                    '<h1>Fixture</h1><div class="story-meta">Fixture</div>'
                    f'<div class="reading-tools only-js"></div><article class="prose">{prose}</article>')
            (dest/route).write_text(body)
            files[route] = hashlib.sha256(body.encode()).hexdigest()
        return files

    def test_public_build_does_not_read_or_emit_local_originals(self):
        policy = {
            'released': RELEASES,
        }
        design = self.root/'design'
        design.mkdir()
        (design/'versions.json').write_text(json.dumps(policy))
        (design/'reader.css').touch()
        destination = self.root/'output/release'
        record = json.dumps({'marker_sha256': 'pin', 'revised_primary_ids': ['S001']}).encode()
        with patch.multiple(reader_versions, ROOT=self.root, DESIGN=design), \
             patch.object(reader_versions.subprocess, 'check_output', return_value=record), \
             patch.object(reader_versions, 'load_release', side_effect=lambda p, d: (
                  self.release(d, p['commit'], p['commit']))):
            reader_versions.build_version_reader(destination)
        routes = {p.name for p in (destination/'stories').iterdir()}
        self.assertEqual(routes, {'S001-fixture.html', 'S001-fixture-alternative.html',
                                  'S001-fixture-archival.html', 'S001-fixture-archival-alternative.html',
                                  'S002-no-comparison.html'})
        single = (destination/self.no_comparison).read_text()
        self.assertNotIn('Story version', single)
        self.assertIn('Illustrated release · Released October 4, 2026', single)
        for route in routes:
            self.assertNotIn('Verified Original', (destination/'stories'/route).read_text())
            self.assertNotIn('No verified Original', (destination/'stories'/route).read_text())

    def test_same_text_illustrated_edition_and_separate_alternate(self):
        current, old = self.root/'current', self.root/'old'
        current_files = self.release(current, 'Same prose', 'remastered')
        old_files = self.release(old, 'Same prose', 'archival')
        reader_versions.render_comparison(current, old, current_files, old_files,
                                          {'S001'}, RELEASES)
        archive = self.route.replace('.html', '-archival.html')
        archived = (current/archive).read_text()
        self.assertIn('aria-current="page"><strong>Earlier illustrated release', archived)
        self.assertIn('Released October 4, 2026 · same text', archived)
        self.assertIn('src="../images/archival.webp"', archived)
        alternate = (current/self.alt).read_text()
        primary, retellings = alternate.split('id="alternate-retellings"', 1)
        self.assertLess(primary.index('Earlier illustrated release'), primary.index('Remastered release'))
        self.assertNotIn('aria-current', primary)
        self.assertIn('aria-current="page"><strong>Illustrated alternate retelling', retellings)
        self.assertIn('Reading now', retellings)
        self.assertIn('Released October 31, 2026', primary)
        self.assertIn(archive, (current/'index.html').read_text())
        self.assertFalse((current/'stories/S002-no-comparison-original.html').exists())


if __name__ == '__main__':
    unittest.main()
