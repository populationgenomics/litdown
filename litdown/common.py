"""Dialect-neutral leaves shared by litdown's XML dialects.

These helpers carry no JATS- or Elsevier-specific knowledge; they're the
bits both :mod:`litdown.jats` and :mod:`litdown.elsevier` would otherwise
duplicate verbatim: namespace-stripping tag helpers, the xlink href
accessor, source-whitespace normalization, table-cell escaping, the inline
typographic leaf formatters, the markdown-table grid builder
(colspan/rowspan expansion + multi-row header collapse), and the layout of
block fragments into a list item, a definition entry or a table cell.

The inline *dispatchers* are deliberately NOT shared — JATS and Elsevier
diverge on cross-ref/link attribute handling enough that one config-driven
function would be more tangled than two small ones. Each dialect keeps its
own dispatcher and calls :func:`inline_wrap` for the shared leaf wrappings.
"""

from __future__ import annotations

import re
import textwrap
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator, Sequence
from typing import NamedTuple

XLINK_NS = 'http://www.w3.org/1999/xlink'
MML_NS = 'http://www.w3.org/1998/Math/MathML'

# ASCII whitespace only: the Unicode spaces publishers use (NBSP, thin space,
# the em-space runs that indent pseudocode listings) are content, not layout.
_ASCII_WS = ' \t\n\r\f\v'
_WS_RUN_RE = re.compile(f'[{_ASCII_WS}]+')


def get_tag(elem: ET.Element) -> str:
    """Return an element's local tag name, stripping any ``{ns}`` prefix."""
    tag = elem.tag
    return tag.split('}', 1)[1] if '}' in tag else tag


# Alias: tests and the Elsevier dialect spell it ``_local``; the JATS code
# spells it ``get_tag``. Same function, two historical names.
_local = get_tag


def xlink_href(elem: ET.Element) -> str:
    return elem.get(f'{{{XLINK_NS}}}href') or elem.get('href') or ''


def norm_ws(text: str) -> str:
    """Collapse ASCII whitespace runs — newlines included — to single spaces.

    Publisher XML (PMC OA JATS and Elsevier alike) is pretty-printed, so an
    element whose content opens with a child carries the indentation newline
    as its ``.text``. Markdown inline constructs are single-line: a newline
    inside a heading, a list item or a table row terminates it. Edges are
    left alone; callers that need them trimmed use :func:`flat`.
    """
    return _WS_RUN_RE.sub(' ', text)


def flat(text: str | None) -> str:
    """:func:`norm_ws` plus edge trimming; ``None`` → ``''``.

    The default for a raw source string that becomes part of a markdown
    line (a label, a name, a metadata value).
    """
    return norm_ws(text).strip(_ASCII_WS) if text else ''


def flat_text(elem: ET.Element | None) -> str:
    """Flattened text content of an element and its descendants ('' if None)."""
    return flat(''.join(elem.itertext())) if elem is not None else ''


def md_escape_cell(text: str) -> str:
    r"""Flatten to one line — a GFM row cannot span lines — and keep every ``|`` from splitting the row.

    Outside a formula (:func:`formula_spans`) a ``|`` is escaped ``\|``. Inside
    one, ``\|`` is LaTeX's double bar to a reader that does not undo the
    table's escape, so a bar is spelled without a ``|``: a single bar ``|`` as
    ``\vert``, a double bar ``\|`` as ``\Vert``, each followed by a space
    where a letter follows. A ``|`` in the column specification of an
    ``array`` or ``tabular`` has no such spelling and is escaped ``\|``.
    """
    line = flat(text)
    out: list[str] = []
    pos = 0
    for span in formula_spans(line):
        out.append(line[pos : span.start].replace('|', '\\|'))
        out.append(span.delimiter + _spell_bars(span.latex(line)) + span.delimiter)
        pos = span.end
    out.append(line[pos:].replace('|', '\\|'))
    return ''.join(out)


# A LaTeX token: an array or tabular column specification, a control word, a control symbol, or a character.
_BAR_TOKEN_RE = re.compile(
    r'(\\begin\{(?:array|tabular)\}\{[^{}]*\})|\\[A-Za-z]+|\\.|.',
    re.DOTALL,
)


def _spell_bars(latex: str) -> str:
    r"""``latex`` with each bar spelled without a ``|``, as :func:`md_escape_cell` says."""
    out: list[str] = []
    for m in _BAR_TOKEN_RE.finditer(latex):
        token = m.group(0)
        if m.group(1):
            out.append(token.replace('|', '\\|'))
            continue
        word = {'|': r'\vert', r'\|': r'\Vert'}.get(token)
        if word is None:
            out.append(token)
            continue
        following = latex[m.end() : m.end() + 1]
        out.append(word + ' ' if following.isascii() and following.isalpha() else word)
    return ''.join(out)


class FormulaSpan(NamedTuple):
    """Where a formula stands in Markdown: ``md[start:end]``, between ``delimiter`` (``$`` or ``$$``) on each side."""

    start: int
    end: int
    delimiter: str

    def latex(self, md: str) -> str:
        """The formula's text between its delimiters in ``md``."""
        width = len(self.delimiter)
        return md[self.start + width : self.end - width]


def formula_spans(md: str) -> Iterator[FormulaSpan]:
    r"""Yield each formula of ``md`` in order, by the delimiter rule litdown writes formulas to.

    Scanning from the start, outside a formula: a backslash escapes the
    character after it; ``$$`` opens a display formula, closed by the next
    ``$$``; and ``$`` before a character that is not whitespace opens an
    inline formula, closed by the next ``$`` on the same line when the
    character before that ``$`` is not whitespace. Inside a formula a
    backslash escapes the character after it. A delimiter with no closing one
    is text, as is a ``$`` before whitespace, so a price (``$5 and $10``) is
    not a formula. Code is not skipped: a formula in monospace text is written
    inside a code span.
    """
    i, n = 0, len(md)
    while i < n:
        ch = md[i]
        if ch == '\\':
            i += 2
        elif md.startswith('$$', i):
            close = _formula_close(md, i + 2, display=True)
            if close is None:
                i += 2
            else:
                yield FormulaSpan(i, close + 2, '$$')
                i = close + 2
        elif ch == '$' and i + 1 < n and md[i + 1] not in _ASCII_WS:
            close = _formula_close(md, i + 1, display=False)
            if close is None:
                i += 1
            else:
                yield FormulaSpan(i, close + 1, '$')
                i = close + 1
        else:
            i += 1


def _formula_close(md: str, i: int, *, display: bool) -> int | None:
    """The offset of the delimiter that closes a formula whose text starts at ``i``; None when none does."""
    n = len(md)
    while i < n:
        ch = md[i]
        if ch == '\\':
            i += 2
        elif display and md.startswith('$$', i):
            return i
        elif not display and ch == '\n':
            return None
        elif not display and ch == '$':
            return i if md[i - 1] not in _ASCII_WS else None
        else:
            i += 1
    return None


def text_carrier(text: str | None) -> ET.Element:
    """An element whose only content is ``text``.

    Lets a bare string — an element's ``.text``, or the ``.tail`` of a child
    that is rendered separately — take its place in a list of children that
    is rendered as one inline run. Both dialects' inline dispatchers render
    an unknown tag as its inner text, which is all a carrier has.
    """
    carrier = ET.Element('#text')
    carrier.text = text
    return carrier


# ---------------------------------------------------------------------------
# Block-fragment layout
# ---------------------------------------------------------------------------

# A block fragment is ``(tag, markdown)``: the source tag it was rendered from
# (``p``/``para`` for a run of inline content), and its markdown. The tag
# decides how the fragment joins its neighbours inside a list item.
BlockFragment = tuple[str, str]

_PARAGRAPH_TAGS = frozenset({'p', 'para'})
_NESTED_LIST_TAGS = frozenset({'list', 'def-list'})

# The list markers CommonMark recognises: an ordinal of up to nine digits
# closed by ``.`` or ``)``, or a bullet. Bullet glyphs publishers put in a
# <label> stand for the bullet marker.
_ORDINAL_MARKER_RE = re.compile(r'\d{1,9}[.)]')
_BARE_ORDINAL_RE = re.compile(r'\d{1,9}')
_BULLET_GLYPHS = frozenset({'•', '◦', '▪', '●', '○', '·', '‣', '⁃', '■', '◆', '▸', '►', '-', '–', '—', '*', '+'})
# Only a bullet or a ``1.``/``1)`` item can interrupt a paragraph; any other
# list line after a paragraph is a lazy continuation of it.
_INTERRUPTING_LIST_RE = re.compile(r'(?:[-*+]|1[.)]) \S')
# At the start of an item's content these would open a heading, a quote or a fence.
_BLOCK_OPENERS = ('#', '>', '`', '~')


def list_marker(label: str, default: str) -> tuple[str, str]:
    """Resolve a list item's label to ``(marker, lead)``: a CommonMark marker, and content that opens the item.

    An ordinal label (``3.``, ``10)``) is the marker verbatim — the markdown
    keeps the source numbering, though a renderer renumbers from the first
    item — and a bare number gets its period; a bullet glyph is the bullet
    marker. Anything else (``(i)``, ``a.``, ``Step 1:``) is not a marker
    CommonMark would parse — the line would be a paragraph and nothing could
    nest under it — so the label opens the item's content behind a bullet
    (``- (i) First.``): the label is the enumerator, so the list type's
    ordinal is not emitted beside it. An empty label yields ``default``.
    """
    label = label.strip()
    if not label:
        return default, ''
    if _ORDINAL_MARKER_RE.fullmatch(label):
        return label, ''
    if _BARE_ORDINAL_RE.fullmatch(label):
        return f'{label}.', ''
    if label in _BULLET_GLYPHS:
        return '-', ''
    return '-', label


def list_item(marker: str, blocks: Sequence[BlockFragment], lead: str = '') -> str:
    """Lay out one markdown list item from its block fragments.

    The first fragment follows ``marker``; every later line is indented by
    the marker's width — CommonMark's content offset — so it stays inside
    the item. A nested list (a fragment tagged ``list`` or ``def-list``)
    follows the line above directly; any other block is a paragraph of its
    own, separated by a blank line — as is a nested list whose first line
    could not interrupt a paragraph (an ordinal other than ``1``, an empty
    item). ``lead`` (a label that is not a marker, see :func:`list_marker`)
    opens the first paragraph, or is a paragraph of its own when the item
    opens with another block; escaped when it would otherwise open a block
    of its own. An item without content is the bare marker.
    """
    if lead:
        if lead.startswith(_BLOCK_OPENERS):
            lead = f'\\{lead}'
        if blocks and blocks[0][0] in _PARAGRAPH_TAGS:
            blocks = [(blocks[0][0], f'{lead} {blocks[0][1]}'), *blocks[1:]]
        else:
            blocks = [('p', lead), *blocks]
    indent = ' ' * (len(marker) + 1)
    lines: list[str] = []
    for i, (tag, md) in enumerate(blocks):
        if i and (tag not in _NESTED_LIST_TAGS or not _INTERRUPTING_LIST_RE.match(md)):
            lines.append('')
        lines.append(textwrap.indent(md, indent))
    body = '\n'.join(lines)
    return f'{marker} {body[len(indent) :]}' if body else marker


def definition_item(term: str, blocks: Sequence[BlockFragment]) -> str:
    """One definition-list entry as a bullet: ``- **term** — definition``.

    The definition's first block joins the term line when it is a paragraph;
    the rest stack under it as in :func:`list_item`. A definition that opens
    with any other block — a nested list, a code fence, a table — keeps the
    term line to itself, the blocks beneath it.
    """
    head = f'**{term}**' if term else ''
    if blocks and blocks[0][0] in _PARAGRAPH_TAGS:
        first = blocks[0][1]
        head = f'{head} — {first}' if head else first
        blocks = blocks[1:]
    return list_item('-', [('p', head), *blocks] if head else list(blocks))


def md_cell(blocks: Iterable[str]) -> str:
    """One GFM cell from block fragments.

    A row cannot span lines, so ``<br>`` separates the fragments and the
    lines within each; the result is escaped and flattened by
    :func:`md_escape_cell`.
    """
    return md_escape_cell('<br>'.join('<br>'.join(md.splitlines()) for md in blocks))


# ---------------------------------------------------------------------------
# Inline leaf formatters
# ---------------------------------------------------------------------------

# Canonical inline-styling tag → markdown wrapping template. Each dialect
# maps its own element names (e.g. JATS <sub> vs Elsevier <inf>) onto these
# canonical keys before calling inline_wrap.
_INLINE_WRAP = {
    'italic': '*{}*',
    'bold': '**{}**',
    'sup': '<sup>{}</sup>',
    'sub': '<sub>{}</sub>',
    'underline': '<u>{}</u>',
    'monospace': '`{}`',
    'strike': '~~{}~~',
}


def inline_wrap(name: str, inner: str) -> str | None:
    """Wrap ``inner`` markdown for a canonical inline-styling tag.

    Returns ``None`` if ``name`` is not a recognised shared leaf, so the
    caller can fall through to its dialect-specific handling.
    """
    tpl = _INLINE_WRAP.get(name)
    return tpl.format(inner) if tpl is not None else None


# ---------------------------------------------------------------------------
# Markdown-table grid builder
# ---------------------------------------------------------------------------


def expand_rows(raw_rows: list[list[tuple[str, int, int]]]) -> list[list[str]]:
    """Expand colspan/rowspan into a rectangular grid of strings.

    Each input row is a list of ``(content, colspan, rowspan)`` tuples.

    colspan > 1: content in the first slot, empty string in the rest
                 (preserves the column label without duplicating it).
    rowspan > 1: content repeated in each spanned row
                 (keeps every row self-contained for an LLM reader).
    """
    if not raw_rows:
        return []
    occupied: dict[tuple[int, int], str] = {}
    for row_idx, cells in enumerate(raw_rows):
        col_idx = 0
        for content, colspan, rowspan in cells:
            # Advance past any cells already occupied by a rowspan above.
            while (row_idx, col_idx) in occupied:
                col_idx += 1
            for dr in range(rowspan):
                for dc in range(colspan):
                    # Repeat content across rowspan; use "" for extra colspan slots.
                    occupied[(row_idx + dr, col_idx + dc)] = content if dc == 0 else ''
            col_idx += colspan

    if not occupied:
        return []
    nrows = max(r for r, _ in occupied) + 1
    ncols = max(c for _, c in occupied) + 1
    return [[occupied.get((r, c), '') for c in range(ncols)] for r in range(nrows)]


def render_grid(
    header_rows_raw: list[list[tuple[str, int, int]]],
    body_rows_raw: list[list[tuple[str, int, int]]],
) -> str:
    """Build a markdown table from normalized ``(content, colspan, rowspan)`` rows.

    Shared by the JATS (XHTML) and Elsevier (CALS) table renderers: each
    dialect translates its own spanning model into the normalized tuple
    rows, then hands them here. Markdown tables only support a single
    header row, so multi-row headers are collapsed column-by-column with
    " / " joins (Nature / extended-data tables routinely use 2-4 levels).
    """
    header_rows = expand_rows(header_rows_raw)
    body_rows = expand_rows(body_rows_raw)

    all_rows = header_rows + body_rows
    if not all_rows:
        return ''

    ncols = max(len(r) for r in all_rows)

    def pad(row: list[str]) -> list[str]:
        return row + [''] * (ncols - len(row))

    def is_decorator(row: list[str]) -> bool:
        text = ''.join(row).strip()
        return text in {'', '<hr/>', '<hr />'}

    real_header_rows = [pad(r) for r in header_rows if not is_decorator(r)]
    if real_header_rows:
        combined = []
        for col in range(ncols):
            seen: list[str] = []
            for r in real_header_rows:
                v = r[col].strip()
                if v and v not in seen:
                    seen.append(v)
            combined.append(' / '.join(seen))
    else:
        combined = []

    lines = []
    if combined:
        lines.append('| ' + ' | '.join(combined) + ' |')
        lines.append('| ' + ' | '.join(['---'] * ncols) + ' |')
    else:
        lines.append('| ' + ' | '.join([''] * ncols) + ' |')
        lines.append('| ' + ' | '.join(['---'] * ncols) + ' |')

    for row in body_rows:
        lines.append('| ' + ' | '.join(pad(row)) + ' |')

    return '\n'.join(lines)
