"""Verify the exact approved comparison artifact before Pages upload."""
import argparse
import hashlib
import json
from pathlib import Path
import re


RECORD = Path(__file__).with_name('reviewed-reader-versions-2026-12-22.json')
ALLOWED_PATH = re.compile(
    r'(?:index\.html|reader\.(?:css|js)|\.nojekyll|'
    r'stories/S\d{3}-[a-z0-9-]+\.html|images/[a-f0-9]+(?:-thumb)?\.webp)'
)
MARKER = '.generated-reader.json'


def verify(root):
    if not root.is_dir() or root.is_symlink():
        raise ValueError('Expected an ordinary Reader directory')
    release = json.loads(RECORD.read_text())
    marker = (root / MARKER).read_bytes()
    if hashlib.sha256(marker).hexdigest() != release['marker_sha256']:
        raise ValueError('Reader marker differs from the reviewed release')
    manifest = json.loads(marker)
    if manifest['scope'] != release['scope'] or manifest['scope'] != 'previously_published_content_only':
        raise ValueError('Reader marker does not authorize a public comparison')
    files = manifest['files']
    if any(not ALLOWED_PATH.fullmatch(name) or name.endswith('-original.html') for name in files):
        raise ValueError('Unexpected public Reader path')
    entries = list(root.rglob('*'))
    direct = {'stories', 'images'}
    if any(p.is_symlink() or (not p.is_file() and p.relative_to(root).as_posix() not in direct) for p in entries):
        raise ValueError('Unexpected symlink or directory in Reader')
    actual = {p.relative_to(root).as_posix() for p in entries if p.is_file()}
    if actual != set(files) | {MARKER}:
        raise ValueError('Reader inventory differs from the reviewed release')
    total = len(marker)
    counts = dict.fromkeys(('primary_defaults', 'alternate_defaults', 'archival_primaries', 'archival_alternates'), 0)
    for name, digest in files.items():
        body = (root / name).read_bytes()
        if hashlib.sha256(body).hexdigest() != digest:
            raise ValueError(f'Reader bytes differ: {name}')
        total += len(body)
        if name.startswith('stories/'):
            if name.endswith('-archival-alternative.html'):
                counts['archival_alternates'] += 1
            elif name.endswith('-archival.html'):
                counts['archival_primaries'] += 1
            elif name.endswith('-alternative.html'):
                counts['alternate_defaults'] += 1
            else:
                counts['primary_defaults'] += 1
    if (len(actual) != release['reader_files'] or total != release['reader_bytes']
            or total >= 1_000_000_000 or sum(counts.values()) != release['story_pages']
            or any(release[key] != count for key, count in counts.items())):
        raise ValueError('Reader coverage or Pages size differs from the reviewed release')
    print(f'PASS: exact comparison snapshot: {len(actual)} files, {total} bytes, {sum(counts.values())} story pages')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reader', type=Path, nargs='?', default=Path('Reader'))
    verify(parser.parse_args().reader)
