"""Check repository documentation links without making network requests."""

import argparse
from functools import cache
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit


DESTINATION = r'(?:<([^>]+)>|([^\s()]+(?:\([^()\s]*\)[^\s()]*)*))'
INLINE_LINK = re.compile(r'\]\([ \t]*' + DESTINATION)
REFERENCE = re.compile(r'^ {0,3}\[(?!\^)[^\]]+\]:[ \t]*' + DESTINATION)
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
HEADING = re.compile(r'^ {0,3}#{1,6}[ \t]+(.+?)\s*#*\s*$')


class HtmlLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.anchors = set()

    def handle_starttag(self, tag, attributes):
        values = dict(attributes)
        for attribute in ("href", "src"):
            if values.get(attribute):
                self.links.append((self.getpos()[0], values[attribute]))
        for attribute in ("id", "name") if tag == "a" else ("id",):
            if values.get(attribute):
                self.anchors.add(values[attribute])


def markdown_lines(text):
    lines = text.splitlines()
    fence = None
    front_matter = bool(lines and lines[0].strip() == "---")
    for number, line in enumerate(lines, 1):
        if front_matter:
            if number > 1 and line.strip() == "---":
                front_matter = False
            yield ""
            continue
        marker = FENCE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = None
            yield ""
        elif marker:
            fence = marker[1]
            yield ""
        else:
            yield line


def github_slug(heading):
    heading = re.sub(r'!?\[([^\]]+)\]\([^)]*\)', r'\1', heading)
    heading = unescape(re.sub(r'<[^>]+>', '', heading)).lower()
    return "".join("-" if char.isspace() else char for char in heading
                   if char.isalnum() or char.isspace() or char in "-_")


@cache
def read_document(path):
    text = path.read_text(encoding="utf-8-sig")
    html = HtmlLinks()
    if path.suffix.lower() == ".html":
        html.feed(text)
        return html.links, html.anchors

    lines = list(markdown_lines(text))
    html.feed("\n".join(lines))
    links = html.links
    anchors = html.anchors
    for index, line in enumerate(lines):
        if heading := HEADING.match(line):
            slug = github_slug(heading[1])
        elif index + 1 < len(lines) and line.strip() and re.fullmatch(r' {0,3}(=+|-+)[ \t]*', lines[index + 1]):
            slug = github_slug(line.strip())
        else:
            slug = ""
        if slug:
            unique = slug
            number = 1
            while unique in anchors:
                unique = f"{slug}-{number}"
                number += 1
            anchors.add(unique)

        line = re.sub(r'(`+).*?\1', '', line)
        matches = list(INLINE_LINK.finditer(line))
        if reference := REFERENCE.match(line):
            matches.append(reference)
        links.extend((index + 1, match[1] or match[2]) for match in matches)
    return links, anchors


def local_target(root, pages, baseurl, source, href):
    url = urlsplit(href)
    if url.scheme or url.netloc:
        return None, ""
    relative = unquote(url.path)
    fragment = unquote(url.fragment)
    source_is_page = source.is_relative_to(pages)
    site_root = pages if source_is_page else root

    if not relative:
        return source, fragment
    if relative.startswith("/"):
        if source_is_page and baseurl:
            if relative != baseurl and not relative.startswith(baseurl + "/"):
                raise ValueError(f"path leaves the published Pages base {baseurl}")
            relative = relative.removeprefix(baseurl)
        target = (site_root / relative.lstrip("/")).resolve()
    else:
        target = (source.parent / relative).resolve()
    if not target.is_relative_to(site_root):
        raise ValueError("path leaves the published Pages directory" if source_is_page else "path leaves the repository")
    if target.is_dir() and (source_is_page or fragment):
        alternatives = ("index.html", "index.md") if source_is_page else ("README.md", "index.html", "index.md")
        for filename in alternatives:
            if (target / filename).is_file():
                return target / filename, fragment
        raise ValueError("directory has no index")
    if source_is_page and target.suffix == ".html" and not target.exists():
        target = target.with_suffix(".md")
    if not target.exists():
        raise ValueError("target does not exist")
    return target, fragment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    root = parser.parse_args().root.resolve()
    pages = root / "docs"
    config = pages / "_config.yml"
    settings = config.read_text(encoding="utf-8-sig") if config.is_file() else ""
    base = re.search(r'^baseurl:\s*["\']?(/[^\s"\'#]*)', settings, re.M)
    baseurl = base[1].rstrip("/") if base else ""
    sources = set(root.glob("README*.md")) | set(pages.rglob("*.md"))
    sources.update(path for path in (root / "CONTRIBUTING.md", root / "SUPPORT.md",
                                     pages / "demo" / "index.html") if path.is_file())
    if not sources:
        parser.error(f"no documentation found under {root}")

    failures = 0
    checked = 0
    for source in sorted(sources):
        links, _ = read_document(source)
        for line, href in sorted(links):
            try:
                target, fragment = local_target(root, pages, baseurl, source, href)
                if target is None:
                    continue
                checked += 1
                if fragment and target.suffix.lower() in (".md", ".html"):
                    _, anchors = read_document(target)
                    if fragment not in anchors:
                        raise ValueError(f"anchor #{fragment} does not exist")
            except ValueError as error:
                failures += 1
                print(f"{source.relative_to(root).as_posix()}:{line}: {href}: {error}", file=sys.stderr)
    if failures:
        print(f"{failures} broken local link(s) in {len(sources)} documents", file=sys.stderr)
        return 1
    print(f"Checked {checked} local links in {len(sources)} documents")
    return 0


if __name__ == "__main__":
    sys.exit(main())
