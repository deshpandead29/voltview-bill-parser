"""Make awkward test bills from the real samples by editing their printed text.

edit(src, dst, [(page_index, old, new, nth)]) replaces `old` with `new` inside the
text runs of a page. nth=None replaces every run that contains it; nth=k only the
k-th such run (0-based). pages= reorders or drops pages; append= adds other PDFs.
"""
import re

from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject

_RUN = re.compile(rb"<([0-9A-Fa-f]+)> Tj")


def runs(src, page):
    data = PdfReader(src).pages[page].get_contents().get_data()
    return [bytes.fromhex(m.decode()).decode("latin-1") for m in _RUN.findall(data)]


def edit(src, dst, edits=(), pages=None, append=()):
    w = PdfWriter(clone_from=str(src))
    by_page = {}
    for e in edits:
        page, old, new = e[:3]
        by_page.setdefault(page, []).append((old, new, e[3] if len(e) > 3 else None))
    for pi, reps in by_page.items():
        page = w.pages[pi]
        data = page.get_contents().get_data()
        seen = {old: 0 for old, _, _ in reps}
        done = {old: 0 for old, _, _ in reps}

        def sub(m):
            t = bytes.fromhex(m.group(1).decode()).decode("latin-1")
            for old, new, nth in reps:
                if old in t:
                    if nth is None or seen[old] == nth:
                        t = t.replace(old, new)
                        done[old] += 1
                    seen[old] += 1
            return b"<" + t.encode("latin-1").hex().upper().encode() + b"> Tj"

        data = _RUN.sub(sub, data)
        for old, n in done.items():
            if not n:
                raise ValueError(f"no text run on page {pi} contains {old!r}")
        s = DecodedStreamObject()
        s.set_data(data)
        page[NameObject("/Contents")] = w._add_object(s)
    if pages is not None or append:
        w2 = PdfWriter()
        for i in (pages if pages is not None else range(len(w.pages))):
            w2.add_page(w.pages[i])
        for extra in append:
            for p in PdfReader(str(extra)).pages:
                w2.add_page(p)
        w = w2
    with open(dst, "wb") as f:
        w.write(f)
    return dst
