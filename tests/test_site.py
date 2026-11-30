"""The web pages (site/): the guide and the reference build with pandoc, and every local link resolves."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / 'site'


@pytest.mark.skipif(shutil.which('pandoc') is None or not SITE.exists(), reason='pandoc or site/ missing (sdist)')
def test_site_builds_and_local_links_resolve(tmp_path):
    out = tmp_path / '_site'
    shutil.copytree(SITE, out)
    (out / 'guide.html').unlink()
    (out / 'build.sh').unlink()
    for f in out.glob('*.md'):
        f.unlink()
    subprocess.run(['sh', str(SITE / 'build.sh'), str(out)], check=True)
    pages = sorted(out.rglob('index.html'))
    assert {p.relative_to(out).as_posix() for p in pages} == {
        f'{lang}{p}index.html' for lang in ('', 'ja/') for p in ('', 'quickstart/', 'guide/', 'scanning/', 'reference/')}
    for page in pages:
        html = page.read_text(encoding='utf-8')
        for link in re.findall(r'(?:href|src)="([^"#:]+)(?:#[^"]*)?"', html):
            target = (page.parent / link).resolve()
            if link.endswith('/'):
                target = target / 'index.html'
            assert target.exists(), f'{page.relative_to(out)} links to {link}, which does not exist'


def test_pages_for_people_have_no_terminal_commands_or_private_details():
    # クイックガイド・手引き・スキャンの取り方は GUI の操作だけで書く（コマンドはリファレンスに。Octavo と同じ方針）。
    # トップは人のためのページなので、コマンドを書かない
    for md in sorted(SITE.glob('*.md')):
        text = md.read_text(encoding='utf-8')
        assert '```' not in text, f'{md.name} has a code block'
        assert 'pip install' not in text and 'refolio make' not in text, md.name
    for html in (SITE / 'index.html', SITE / 'ja' / 'index.html'):
        text = html.read_text(encoding='utf-8')
        assert '<code>' not in text, f'{html.relative_to(SITE)} shows a command'
    for f in SITE.rglob('*'):
        if f.is_file() and f.suffix in ('.md', '.html', '.css', '.sh', '.svg'):
            text = f.read_text(encoding='utf-8')
            assert '/home/' not in text and 'University' not in text, f'{f.relative_to(SITE)}'
