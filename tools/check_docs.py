"""Check AIOS repository Markdown navigation offline using only the standard library."""

from pathlib import Path
import posixpath
import re
import sys
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
AREAS = (".agents", "docs", "hosted", "kernel", "models", "os", "store", "tools")
LINK = re.compile(r'\]\((?:<([^>\n]+)>|([^\s()]+))(?:\s+"[^"]*")?\)')
ID = re.compile(r"""<a\s+(?:id|name)=["']([^"']+)["']""")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def scan(path):
    """Recognize the local inline-link, heading and fenced block forms used here."""
    anchors, links = set(), []
    opening = None
    for line_no, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        fence = FENCE.match(line)
        if opening:
            if fence and fence[1].startswith(opening[0]) and not fence[2].strip():
                opening = None
            continue
        if fence:
            opening = (fence[1], line_no)
            continue
        if re.match(r"^#{1,6} ", line):
            title = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line.split(" ", 1)[1])
            base = re.sub(r"[^\w -]", "", title.strip().lower()).replace(" ", "-")
            slug, index = base, 0
            while slug in anchors:
                index += 1
                slug = f"{base}-{index}"
            anchors.add(slug)
        plain = re.sub(r"(`+).+?\1", "", line)
        anchors.update(ID.findall(plain))
        for match in LINK.finditer(plain):
            target = match[1] or match[2]
            if not target.startswith(("https://", "http://", "mailto:")):
                links.append((line_no, target))
    return anchors, links, opening


def check(root):
    root = root.resolve()
    pages = set(root.glob("*.md"))
    for area in AREAS:
        pages.update((root / area).rglob("*.md"))
    docs = {p: scan(p) for p in sorted(pages)}
    errors = []
    names = {p.relative_to(root).as_posix() for p in pages}
    count = 0
    linked = {}
    for source, (_, links, opening) in docs.items():
        name = source.relative_to(root).as_posix()
        linked[name] = set()
        if opening:
            errors.append(f"{name}:{opening[1]} unclosed fence")
        for number, raw in links:
            count += 1
            try:
                url = urlsplit(raw)
            except ValueError:
                errors.append(f"{name}:{number} {raw} malformed link")
                continue
            path = unquote(url.path)
            here = f"{name}:{number} {raw}"
            if url.scheme or url.netloc or path.startswith(("/", "\\")) or "\\" in path:
                errors.append(f"{here} use a relative path")
                continue
            relative = posixpath.normpath(posixpath.join(posixpath.dirname(name), path)) if path else name
            if relative == ".." or relative.startswith("../") or relative.startswith("build/"):
                errors.append(f"{here} use a repository source or verifier")
                continue
            dest = (source.parent / path).resolve() if path else source
            if not dest.is_relative_to(root) or dest.is_relative_to(root / "build"):
                errors.append(f"{here} use code for local artifacts and link a source or verifier")
                continue
            if not dest.exists():
                errors.append(f"{here} missing target")
                continue
            if dest in docs and relative not in names:
                errors.append(f"{here} check filename case or link directly to the page")
                continue
            linked[name].add(dest.relative_to(root).as_posix())
            if url.fragment and dest in docs and unquote(url.fragment) not in docs[dest][0]:
                errors.append(f"{here} missing heading or id")

    # Require a route from the single documentation index to each design page.
    index = "docs/README.md"
    expected = {p for p in linked if p.startswith("docs/")} - {index}
    for missing in sorted(expected - linked.get(index, set())):
        errors.append(f"{index} missing entry for {missing}")
    for folder in sorted((root / ".agents/skills").glob("aios-*")):
        if not folder.is_dir():
            continue
        path = folder / "SKILL.md"
        key = path.relative_to(root).as_posix()
        if key not in names:
            errors.append(f"{key} missing skill")
            continue
        header = path.read_text(encoding="utf-8-sig").split("---", 2)
        if len(header) != 3 or header[0] or f"name: {folder.name}" not in header[1].splitlines():
            errors.append(f"{key} expected front matter name {folder.name}")
        if key not in linked.get(".agents/README.md", set()):
            errors.append(f".agents/README.md missing entry for {key}")
    return errors, len(docs), count


if __name__ == "__main__":
    issues, pages, links = check(ROOT)
    for issue in issues:
        print(issue, file=sys.stderr)
    print(f"Markdown pages={pages} local_links={links} errors={len(issues)}")
    sys.exit(bool(issues))
