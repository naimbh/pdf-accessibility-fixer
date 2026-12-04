"""Generate small test PDFs for audit.py and verify.py, and check that each script reports what it should.

usage: python3 tests/make_test_pdfs.py OUT_DIR [--check]
Writes, for each verify case, OUT_DIR/<case>.original.pdf and OUT_DIR/<case>.fixed.pdf, and the audit
files OUT_DIR/audit-<case>.pdf. Every file is built from scratch with pikepdf (Helvetica, one of the
standard 14 fonts, so no font file is needed). A fixed file differs from its original only by tags,
metadata or one deliberate fault, so the pages render the same unless the case says otherwise.
--check also runs scripts/verify.py and scripts/audit.py on the files and prints, per case, what was
expected and what came back. Exit code 0 = every case as expected, 1 = at least one was not.

Verify cases (original -> fixed):
  baseline       untagged -> tagged, with title, language and one H1: PASS, no warning
  coverage       two of four paragraphs left out of the tag tree: coverage warning
  heading_skip   H1 then H3: heading warning
  figure_no_alt  a Figure without /Alt: FAIL
  pixels         one line of text moved by 2 pt: FAIL
  tool_names     /Producer names the tool: FAIL
  ligatures      original text extracts as U+FB01/U+FB02, fixed as "fi"/"fl": no lost-characters warning,
                 and coverage counts each ligature glyph once (100%, not more)
  lost_text      original as in ligatures, the fixed file's ligatures extract as junk: lost-characters warning
  no_spaces      words placed apart by kerning, with no space characters: space-ratio warning
  blank_page     the baseline pair plus a second page with no content stream at all: PASS, no crash
Audit cases:
  untagged       -> TAG
  tagged         the baseline fixed file -> REPAIR
  outlined       no text, only 400 letter-like vector paths -> OCR+TAG"""
import sys, subprocess, pathlib, pikepdf
from pikepdf import Array, Dictionary, Name, String

W, H = 612, 792
WORDS = ("the quick study of public reasons finds that each official claim rests on shared evidence and "
         "careful review so that a reader can follow the argument from premise to conclusion without "
         "having to guess at what was meant by any single term in the text").split()
LIG_WORDS = "the final office defines a fluent field of flat and fine figures that flow".split()

def lines(n, words, width=72, start=0):
    out, i = [], start
    for _ in range(n):
        line = ""
        while len(line) < width:
            line += words[i % len(words)] + " "; i += 1
        out.append(line.strip())
    return out

def esc(s): return s.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")

def text_block(y, ls, size=10, x=72, encode=lambda s: s.encode("cp1252"), spaces=True):
    """One BT..ET block, one line each. spaces False: each word is its own string in a TJ array,
    moved apart by a kerning offset the width of a space, so no space character is drawn."""
    ops = [b"BT", b"/F1 %d Tf" % size, b"%d %d Td" % (x, y), b"%d TL" % (size + 4)]
    for k, l in enumerate(ls):
        if k: ops.append(b"T*")
        if spaces: ops.append(b"(" + esc(encode(l)) + b") Tj")
        else: ops.append(b"[" + b" -278 ".join(b"(" + esc(encode(w)) + b")" for w in l.split()) + b"] TJ")
    return b"\n".join(ops + [b"ET"]), y - (size + 4) * len(ls) - 12

def page_blocks(shift=0, encode=lambda s: s.encode("cp1252"), words=WORDS, figure=False, spaces=True):
    """[(role, bytes)] for one page: a heading, a subheading, four paragraphs and, optionally, a figure.
    shift moves the third paragraph down by that many points."""
    out, y = [], 720
    b, y = text_block(y, ["Shared Reasons in Public Life"], size=18, encode=encode); out.append(("H1", b))
    b, y = text_block(y, ["Evidence and review"], size=13, encode=encode); out.append(("H2", b))
    for k in range(4):
        b, y = text_block(y - (shift if k == 2 else 0), lines(5, words, start=31 * k), encode=encode, spaces=spaces)
        y += shift if k == 2 else 0
        out.append(("P", b))
    if figure:
        out.append(("Figure", b"q 0.5 g 230 %d 150 90 re f 0 g 280 %d m 330 %d l 305 %d l h f Q"
                    % (y - 110, y - 95, y - 95, y - 35)))
    return out

def unicode_cmap(pairs):
    """A /ToUnicode CMap: codes 0x20-0x7E map to themselves, then the (code, hex) pairs override them."""
    body = "".join(f"<{c:02X}> <{u}>\n" for c, u in pairs)
    return ("/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
            "/CMapName /Adobe-Identity-UCS def /CMapType 2 def\n"
            "1 begincodespacerange <00> <FF> endcodespacerange\n"
            "1 beginbfrange <20> <7E> <0020> endbfrange\n"
            f"{len(pairs)} beginbfchar\n{body}endbfchar\n"
            "endcmap CMapName currentdict /CMap defineresource pop end end\n").encode("ascii")

def build(path, blocks, tag=None, title="Shared Reasons in Public Life", lang="en-US", alt=True,
          producer=None, differences=None, cmap=None, raw=False):
    """Write one page. tag None: untagged. tag a set of block indexes: those blocks are marked content
    in a tag tree (Document > its roles); the others are drawn bare, neither tagged nor artifact."""
    pdf = pikepdf.new()
    font = Dictionary(Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica)
    if differences:
        font.Encoding = Dictionary(Type=Name.Encoding, BaseEncoding=Name.WinAnsiEncoding, Differences=Array(differences))
    else:
        font.Encoding = Name.WinAnsiEncoding
    if cmap: font.ToUnicode = pdf.make_stream(cmap)
    content = b""
    if raw: content = blocks
    else:
        mcid, kids = 0, []
        for n, (role, b) in enumerate(blocks):
            if tag is not None and n in tag:
                content += b"/%s <</MCID %d>> BDC\n%s\nEMC\n" % (role.encode(), mcid, b)
                kids.append((role, mcid)); mcid += 1
            else: content += b + b"\n"
    page = pdf.add_blank_page(page_size=(W, H))
    page.Resources = Dictionary(Font=Dictionary(F1=font))
    page.Contents = pdf.make_stream(content)
    if tag is not None:
        doc = pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name.Document))
        elems = []
        for role, m in kids:
            e = Dictionary(Type=Name.StructElem, S=Name("/" + role), P=doc, Pg=page.obj, K=m)
            if role == "Figure" and alt: e.Alt = String("Grey box with a dark triangle")
            elems.append(pdf.make_indirect(e))
        doc.K = Array(elems)
        root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot, K=doc,
                                            ParentTree=Dictionary(Nums=Array([0, Array(elems)])), ParentTreeNextKey=1))
        doc.P = root
        page.StructParents = 0
        pdf.Root.StructTreeRoot = root
        pdf.Root.MarkInfo = Dictionary(Marked=True)
        pdf.Root.Lang = String(lang)
        pdf.Root.ViewerPreferences = Dictionary(DisplayDocTitle=True)
        pdf.docinfo.Title = String(title)
    if producer: pdf.docinfo.Producer = String(producer)
    pdf.save(path, deterministic_id=True)

def ligature_encode(s):
    return s.encode("cp1252").replace(b"fi", b"\x1f").replace(b"fl", b"\x1e")

def make(out):
    out.mkdir(parents=True, exist_ok=True)
    base = page_blocks()
    every = set(range(len(base)))
    def pair(case, orig_blocks, fixed_blocks, fixed_tag=None, **kw):
        build(out / f"{case}.original.pdf", orig_blocks, **{k: v for k, v in kw.items() if k in ("differences",)},
              cmap=kw.get("orig_cmap"))
        build(out / f"{case}.fixed.pdf", fixed_blocks, tag=every if fixed_tag is None else fixed_tag,
              **{k: v for k, v in kw.items() if k in ("differences", "producer", "alt")}, cmap=kw.get("fixed_cmap"))
    pair("baseline", base, base)
    pair("coverage", base, base, fixed_tag=every - {3, 4})
    skip = [("H3" if r == "H2" else r, b) for r, b in base]
    pair("heading_skip", base, skip)
    fig = page_blocks(figure=True)
    build(out / "figure_no_alt.original.pdf", fig)
    build(out / "figure_no_alt.fixed.pdf", fig, tag=set(range(len(fig))), alt=False)
    pair("pixels", base, page_blocks(shift=2))
    pair("tool_names", base, base, producer="pikepdf 9.4")
    lig = page_blocks(encode=ligature_encode, words=LIG_WORDS)
    diffs = [0x1E, Name("/fl"), Name("/fi")]
    pair("ligatures", lig, lig, differences=diffs, orig_cmap=unicode_cmap([(0x1E, "FB02"), (0x1F, "FB01")]),
         fixed_cmap=unicode_cmap([(0x1E, "0066006C"), (0x1F, "00660069")]))
    pair("lost_text", lig, lig, differences=diffs, orig_cmap=unicode_cmap([(0x1E, "FB02"), (0x1F, "FB01")]),
         fixed_cmap=unicode_cmap([(0x1E, "FFFD"), (0x1F, "FFFD")]))
    for kind in ("original", "fixed"):
        p = pikepdf.open(out / f"baseline.{kind}.pdf")
        del p.add_blank_page(page_size=(W, H)).obj["/Contents"]
        p.save(out / f"blank_page.{kind}.pdf", deterministic_id=True)
    run = page_blocks(spaces=False)
    pair("no_spaces", run, run)
    build(out / "audit-untagged.pdf", base)
    build(out / "audit-tagged.pdf", base, tag=every)
    paths = b"0 g\n" + b"".join(b"%d %d m %d %d l %d %d l h f\n" % (72 + 18 * (k % 25), 700 - 22 * (k // 25),
                                76 + 18 * (k % 25), 712 - 22 * (k // 25), 80 + 18 * (k % 25), 700 - 22 * (k // 25))
                                for k in range(400))
    build(out / "audit-outlined.pdf", paths, raw=True)

# case: (exit code, text that must appear, text that must not appear)
VERIFY = {
    "baseline": (0, [], ["WARNING"]),
    "coverage": (0, ["characters are not in the tag tree"], []),
    "heading_skip": (0, ["heading levels skipped (H1 to H3)"], []),
    "figure_no_alt": (1, ["1 figures without alt text"], []),
    "pixels": (1, ["pixels differ"], []),
    "tool_names": (1, ["tool traces in metadata"], []),
    "ligatures": (0, ["1082 of 1082 characters reachable"], ["lost"]),
    "lost_text": (0, ["extractable characters"], []),
    "no_spaces": (0, ["almost no spaces"], []),
    "blank_page": (0, ["PASS"], ["Traceback"]),
}
AUDIT = {"untagged": "path: TAG ", "tagged": "path: REPAIR ", "outlined": "path: OCR+TAG "}

def check(out):
    scripts = pathlib.Path(__file__).resolve().parent.parent / "scripts"
    bad = 0
    for case, (code, want, unwanted) in VERIFY.items():
        r = subprocess.run([sys.executable, scripts / "verify.py", out / f"{case}.original.pdf", out / f"{case}.fixed.pdf"],
                           capture_output=True, text=True)
        text = r.stdout + r.stderr
        miss = [w for w in want if w not in text] + [f"no {u!r}" for u in unwanted if u in text]
        ok = r.returncode == code and not miss
        bad += not ok
        print(f"{'ok  ' if ok else 'BAD '} verify {case}: exit {r.returncode} (expected {code})" + (f"; missing: {miss}" if miss else ""))
        if not ok: print("     " + text.strip().replace("\n", "\n     "))
    for case, want in AUDIT.items():
        r = subprocess.run([sys.executable, scripts / "audit.py", out / f"audit-{case}.pdf"], capture_output=True, text=True)
        ok = want in r.stdout
        bad += not ok
        print(f"{'ok  ' if ok else 'BAD '} audit {case}: expected {want.strip()!r}")
        if not ok: print("     " + (r.stdout + r.stderr).strip().replace("\n", "\n     "))
    return bad

if __name__ == "__main__":
    if len(sys.argv) < 2: sys.exit(__doc__)
    out = pathlib.Path(sys.argv[1])
    make(out)
    print(f"wrote {len(list(out.glob('*.pdf')))} PDFs to {out}")
    if "--check" in sys.argv: sys.exit(1 if check(out) else 0)
