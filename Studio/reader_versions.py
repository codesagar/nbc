"""Build a comparison reader from hash-pinned released Reader snapshots."""
from datetime import date
import hashlib
import html
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile

from build_reader import DESIGN, ROOT, full_file_hashes, plain, sha, verify_site

ARTICLE = '<article class="prose">'
TOOLS = '<div class="reading-tools '
STORY = re.compile(r'stories/(S\d{3})-[a-z0-9-]+\.html')
ART = re.compile(r'<figure>\s*<img src="\.\./(images/[^"]+)"[^>]*>\s*</figure>')
RELEASE_FILE = re.compile(r'(?:index\.html|reader\.(?:css|js)|\.nojekyll|\.generated-reader\.json|'
                          r'stories/S\d{3}-[a-z0-9-]+\.html|images/[a-f0-9]+(?:-thumb)?\.webp)')


def load_release(policy, dest):
    """Stage and verify exactly the Reader bytes from a recorded deployment."""
    if policy['eligibility'] != 'previously_published':
        raise ValueError('Version source is not marked previously published')
    commit = policy['commit']
    dest.mkdir()
    with subprocess.Popen(['git', 'archive', commit, 'Reader'], cwd=ROOT, stdout=subprocess.PIPE) as git:
        with tarfile.open(fileobj=git.stdout, mode='r|') as archive:
            for member in archive:
                if member.isdir():
                    continue
                name = member.name.removeprefix('Reader/')
                if not member.name.startswith('Reader/') or not member.isfile() or not RELEASE_FILE.fullmatch(name):
                    raise ValueError(f'Unexpected path in released Reader: {member.name}')
                path = dest/name
                path.parent.mkdir(exist_ok=True)
                with archive.extractfile(member) as source, path.open('xb') as output:
                    shutil.copyfileobj(source, output)
        if git.wait():
            raise ValueError(f'Cannot read recorded Reader commit {commit}; full release history is needed')
    marker = dest/'.generated-reader.json'
    if sha(marker) != policy['marker_sha256']:
        raise ValueError(f'Reader manifest differs from the verified deployment: {commit}')
    files = json.loads(marker.read_text())['files']
    actual = {p.relative_to(dest).as_posix(): p for p in dest.rglob('*') if p.is_file() and p != marker}
    if set(files) != set(actual) or any(
        files[name] != digest for name, digest in zip(actual, full_file_hashes(actual.values()))
    ):
        raise ValueError(f'Reader contents differ from the verified deployment: {commit}')
    return files


def prose_of(page):
    return page.split(ARTICLE, 1)[1].split('</article>', 1)[0]


def story_identity(page, pinned_files):
    """Separate visible words from edition-specific image bytes and placements."""
    pieces = ART.split(prose_of(page))
    text = ' '.join(' '.join(plain(part) for part in pieces[::2]).split())
    illustrations = []
    preceding_words = 0
    for passage, path in zip(pieces[::2], pieces[1::2]):
        preceding_words += len(plain(passage).split())
        illustrations.append((preceding_words, pinned_files[path]))
    return text, tuple(illustrations)


def archived_route(page):
    if page.endswith('-alternative.html'):
        return page.removesuffix('-alternative.html') + '-archival-alternative.html'
    return page.removesuffix('.html') + '-archival.html'


def edition_page(page, old, new, suffix, label):
    page, replaced = re.subn(r'data-story="([^"]+)"', rf'data-story="\g<1>-{suffix}"', page, count=1)
    if replaced != 1 or f'data-page="{old}"' not in page:
        raise ValueError(f'Page identity differs from expected route: {old}')
    page = page.replace(f'data-page="{old}"', f'data-page="{new}"', 1)
    page = page.replace('</title>', f' — {html.escape(label)}</title>', 1)
    return re.sub(r'data-title="([^"]+)"', rf'data-title="\g<1> — {html.escape(label, quote=True)}"', page, count=1)


def version_selector(main, alternates, selected):
    """Render each group in its given reading order; the route sets the selection."""
    if len(main) == 1 and not alternates:
        label, detail = main[selected]
        return f'<p class="story-edition">{html.escape(label)} · {html.escape(detail)}</p>\n'

    def group(choices, heading, hint, anchor):
        items = []
        for page, (label, detail) in choices.items():
            text = f'<strong>{html.escape(label)}</strong>'
            if detail:
                text += f' <span class="version-detail">{html.escape(detail)}</span>'
            if page == selected:
                item = f'<span aria-current="page">{text} <span class="version-current">Reading now</span></span>'
            else:
                item = f'<a href="{html.escape(Path(page).name, quote=True)}">{text}</a>'
            items.append(f'<li>{item}</li>')
        return (f'<section class="version-group" aria-labelledby="{anchor}">'
                f'<h3 id="{anchor}">{heading}</h3><p>{hint}</p><ol>{"".join(items)}</ol></section>')

    primary = group(main, 'Main editions', 'Oldest to newest' if len(main) > 1 else 'The main telling', 'main-editions')
    alternate = group(alternates, 'Alternate retellings', 'A different telling of the story', 'alternate-retellings') if alternates else ''
    return ('<nav class="story-versions" aria-labelledby="version-label">'
            f'<h2 id="version-label">Story version history</h2>{primary}{alternate}</nav>\n')


def release_detail(value):
    released = date.fromisoformat(value)
    return f'Released {released:%B} {released.day}, {released.year}'


def render_comparison(dest, archival_dir, current_files, archival_files, reviewed_ids, released):
    published_pages = sorted(p for p in current_files if STORY.fullmatch(p))
    if set(published_pages) != {p for p in archival_files if STORY.fullmatch(p)}:
        raise ValueError('Released story routes differ; reconcile stable IDs before comparing')
    groups = {}
    compared_mains = set()
    earlier = release_detail(released['archival']['release_date'])
    later = release_detail(released['current']['release_date'])
    for route in published_pages:
        sid = STORY.fullmatch(route)[1]
        main = not route.endswith('-alternative.html')
        current = (dest/route).read_text(encoding='utf-8')
        historic = (archival_dir/route).read_text(encoding='utf-8')
        current_identity = story_identity(current, current_files)
        historic_identity = story_identity(historic, archival_files)
        distinct = current_identity != historic_identity
        same_words = current_identity[0] == historic_identity[0]
        if distinct and main:
            compared_mains.add(sid)
        main_versions, alternates = groups.setdefault(sid, ({}, {}))
        versions = main_versions if main else alternates
        if distinct:
            label = 'Archival illustrated' if main else 'Archival illustrated · alternate telling'
            display = 'Earlier illustrated release' if main else 'Earlier illustrated retelling'
            detail = earlier
            if same_words:
                label += ' (same text)'
                detail += ' · same text'
            new_route = archived_route(route)
            versions[new_route] = ((display, detail), edition_page(historic, route, new_route, 'archival', label))
            for path in ART.findall(prose_of(historic)):
                if path in current_files and current_files[path] != archival_files[path]:
                    raise ValueError(f'Released illustration name collision: {path}')
                if not (dest/path).exists():
                    (dest/path).hardlink_to(archival_dir/path)
        if distinct:
            display = 'Remastered release' if main else 'Remastered retelling'
        else:
            display = 'Illustrated release' if main else 'Illustrated alternate retelling'
        versions[route] = ((display, later if distinct else earlier), current)

    if compared_mains != reviewed_ids:
        raise ValueError('Compared story IDs do not match the reviewed release')

    routes = []
    for sid, (main_versions, alternates) in groups.items():
        main_choices = {page: label for page, (label, _) in main_versions.items()}
        alt_choices = {page: label for page, (label, _) in alternates.items()}
        for route, (_, page) in (main_versions | alternates).items():
            if page.count(TOOLS) != 1:
                raise ValueError(f'Cannot place the story version selector: {route}')
            controls = version_selector(main_choices, alt_choices, route)
            (dest/route).write_text(page.replace(TOOLS, controls+TOOLS, 1), encoding='utf-8')
            routes.append(route)
    index = dest/'index.html'
    landing = index.read_text(encoding='utf-8')
    updated, n = re.subn(r'data-pages="[^"]*"', f'data-pages="{"|".join(sorted(routes))}"', landing, count=1)
    if n != 1:
        raise ValueError('Unknown Reader index format')
    index.write_text(updated, encoding='utf-8')
    return len(routes)


def build_version_reader(output):
    """Create a fresh comparison build outside the working Reader and Git tree."""
    target = output.absolute()
    local_outputs = (ROOT/'output').resolve()
    resolved = target.resolve()
    if (not resolved.is_relative_to(local_outputs) or resolved == local_outputs
            or resolved.is_relative_to(ROOT/'Reader') or target.is_symlink()):
        raise ValueError('Version builds must go to a fresh directory under NBC output/')
    if target.exists():
        raise ValueError('Choose a new version build directory; existing output is preserved')
    policy = json.loads((DESIGN/'versions.json').read_text(encoding='utf-8'))
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.nbc-versions-', dir=target.parent) as stage:
        dest, archival_dir = Path(stage)/'current', Path(stage)/'archival'
        current, archival = policy['released']['current'], policy['released']['archival']
        current_files = load_release(current, dest)
        archival_files = load_release(archival, archival_dir)
        record = json.loads(subprocess.check_output(
            ['git', 'show', f'{current["commit"]}:{current["release_record"]}'], cwd=ROOT))
        if record['marker_sha256'] != current['marker_sha256']:
            raise ValueError('Release record and current snapshot pin disagree')
        count = render_comparison(dest, archival_dir, current_files, archival_files,
                                  set(record['revised_primary_ids']), policy['released'])
        shutil.copyfile(DESIGN/'reader.css', dest/'reader.css')
        if verify_site(dest) != count + 1:
            raise ValueError('Version reader page count does not match the generated routes')
        files = sorted(p for p in dest.rglob('*') if p.is_file() and p.name != '.generated-reader.json')
        marker = {
            'generator': 'Studio/build_reader.py (version reader)',
            'scope': 'previously_published_content_only',
            'files': dict(zip((p.relative_to(dest).as_posix() for p in files), full_file_hashes(files))),
        }
        (dest/'.generated-reader.json').write_text(json.dumps(marker, indent=2)+'\n', encoding='utf-8')
        # An existing generated Reader (or any other nonempty directory) cannot
        # be overwritten by rename, including one that appeared during staging.
        dest.rename(resolved)
    print(f'Built {count} story pages from previously published editions. Open {target}/index.html.')
