"""Convert JATS XML — an article, or a BITS book part — to semantically-richer Markdown.

Public entry points: :func:`render` for an ``<article>`` root and
:func:`render_book_part_wrapper` for a ``<book-part-wrapper>`` root.
"""

from __future__ import annotations

import re
import textwrap
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping

from litdown import common, mathml

__all__ = ['render', 'render_book_part_wrapper']


# Mapping from common <ext-link ext-link-type="..."> values to a URL
# template. PMC encodes accession numbers as ext-links with the bare
# accession in xlink:href; resolving them to the appropriate database
# makes the markdown directly usable downstream.
# The <xref> kinds that point at a footnote: their text is the footnote's marker.
_FOOTNOTE_REF_TYPES = frozenset({'table-fn', 'fn'})

_EXT_LINK_RESOLVERS = {
    'pmc:entrez-protein': 'https://www.ncbi.nlm.nih.gov/protein/{}',
    'pmc:entrez-nucleotide': 'https://www.ncbi.nlm.nih.gov/nuccore/{}',
    'pmc:entrez-gene': 'https://www.ncbi.nlm.nih.gov/gene/{}',
    'pmc:pubmed': 'https://pubmed.ncbi.nlm.nih.gov/{}',
    'pmc:pmc': 'https://www.ncbi.nlm.nih.gov/pmc/articles/{}/',
    'ddbj-embl-genbank': 'https://www.ncbi.nlm.nih.gov/nuccore/{}',
    'gen-bank': 'https://www.ncbi.nlm.nih.gov/nuccore/{}',
    'genpept': 'https://www.ncbi.nlm.nih.gov/protein/{}',
    'protein': 'https://www.ncbi.nlm.nih.gov/protein/{}',
    'pubmed': 'https://pubmed.ncbi.nlm.nih.gov/{}',
    'pdb': 'https://www.rcsb.org/structure/{}',
    'doi': 'https://doi.org/{}',
    'ec': 'https://enzyme.expasy.org/EC/{}',
    'go': 'https://amigo.geneontology.org/amigo/term/{}',
    'uniprot': 'https://www.uniprot.org/uniprotkb/{}',
}


def _object_id_doi_link(elem: ET.Element) -> str:
    """Return a markdown DOI link for a child <object-id pub-id-type='doi'>.

    Returns empty string if absent. PLOS uses these to attach a per-figure /
    per-table DOI distinct from the article DOI.
    """
    for oid in elem.findall('object-id'):
        if oid.get('pub-id-type') == 'doi':
            val = common.flat(oid.text)
            if val:
                return f'[doi:{val}](https://doi.org/{val})'
    return ''


def _caption_text(caption: ET.Element | None) -> str:
    """Render a <caption>'s contents to markdown.

    JATS <caption> permits a <title> followed by zero or more <p>s.
    Both should appear in the rendered output (title as the lead
    sentence, paragraphs as the body). Render children in document
    order so any title-then-prose structure is preserved.
    """
    if caption is None:
        return ''
    parts = []
    for child in caption:
        tag = common.get_tag(child)
        if tag in ('title', 'p'):
            text = inline_to_md(child).strip()
            if text:
                parts.append(text)
    return ' '.join(parts)


def _extract_tex(tex_math_el: ET.Element) -> str:
    r"""Pull the actual math expression out of a <tex-math> element.

    Springer/Nature publishing toolchains often wrap the expression in a
    full minimal documentclass so the equation can be compiled as a
    standalone PDF for typesetting:

        \\documentclass[12pt]{minimal}
        \\usepackage{...}
        \\begin{document}
        $\\log_2 q_{ij} = \\sum_r x_{jr}\\beta_{ir}$
        \\end{document}

    Strip the wrapping and the outer $/$$ delimiters; return just the
    body. If no documentclass wrapping is present, return the trimmed
    text as-is.
    """
    text = ''.join(tex_math_el.itertext())
    m = re.search(r'\\begin\{document\}(.*?)\\end\{document\}', text, re.DOTALL)
    if m:
        text = m.group(1)
    # Some publishers' templates open the document body with ``}{}`` before the delimited math.
    text = re.sub(r'^[{}]+(?=\$)', '', text.strip())
    if text.startswith('$$') and text.endswith('$$'):
        text = text[2:-2].strip()
    elif text.startswith('$') and text.endswith('$'):
        text = text[1:-1].strip()
    return text


# Elements that carry math in running text outside an <inline-formula>.
_BARE_MATH_TAGS = frozenset({'math', 'tex-math', 'alternatives'})


def _bare_math_source(el: ET.Element) -> ET.Element | None:
    """The <math> or <tex-math> a bare <math>, <tex-math> or <alternatives> is written from.

    An <alternatives> is written from its <tex-math> child, else its <math>
    child (namespaced or not); None when it has neither child.
    """
    if common.get_tag(el) in ('math', 'tex-math'):
        return el
    for math_tag in ('tex-math', 'math'):
        math = next((alt for alt in el if common.get_tag(alt) == math_tag), None)
        if math is not None:
            return math
    return None


def _bare_math_md(el: ET.Element) -> str:
    """Render a bare <math>, <tex-math> or <alternatives> in running text as inline math.

    An <alternatives> yields one alternative — the one :func:`_bare_math_source`
    picks, else :func:`_formula_body`'s, else the first alternative that
    renders as inline text — never every alternative in turn.
    """
    source = _bare_math_source(el)
    if source is None:
        return _formula_body(el, display=False) or next((md for alt in el if (md := inline_to_md(alt).strip())), '')
    return _formula_md(source, el.get('id') or source.get('id'), display=False)


def _heading(level: int, text: str) -> str:
    """An ATX heading at ``level``, clamped to the six Markdown has."""
    return f'{"#" * min(level, 6)} {text}'


# ---------------------------------------------------------------------------
# Inline renderer  (elem → markdown string, no trailing newline)
# ---------------------------------------------------------------------------


def _footnote_marker(inner: str) -> str:
    """A footnote reference's rendered text as a superscript, with the whitespace around it left outside."""
    marker = inner.strip()
    if marker.startswith('<sup>') and marker.endswith('</sup>'):
        return inner  # the source superscripts the marker inside the reference
    lead, trail = inner[: len(inner) - len(inner.lstrip())], inner[len(inner.rstrip()) :]
    return f'{lead}<sup>{marker}</sup>{trail}'


def _xref_md(xref: ET.Element, inner: str, *, in_sup: bool) -> str:
    """An <xref> whose content rendered as ``inner``: a link to a reference, figure or table, or a footnote's marker."""
    ref_type = xref.get('ref-type', '')
    # A reference to several targets lists their ids space-separated; a link takes one.
    targets = xref.get('rid', '').split()
    target = targets[0] if targets else ''
    if ref_type in ('bibr', 'fig', 'table'):
        # For a citation the surrounding text already provides [...] brackets; just make the number a hyperlink.
        return f'[{inner}](#{target})'
    if ref_type in _FOOTNOTE_REF_TYPES and inner.strip() and not in_sup:
        # A footnote marker sits flush against the value it annotates ("P1" + "a", "0.05" + "3").
        # Unmarked it reads as part of the value; the footnote's own label is a superscript too.
        return _footnote_marker(inner)
    return inner


def inline_to_md(elem: ET.Element | None, replace: Mapping[ET.Element, str] | None = None) -> str:
    """Render an element's mixed content as inline Markdown.

    Output is always a single line: PMC OA JATS is pretty-printed, and
    every markdown construct this feeds (heading, list item, table row,
    caption line) is line-terminated. See :func:`common.norm_ws`. An
    emphasis run is written as Markdown or HTML by
    :func:`common.resolve_emphasis`. A descendant in ``replace`` is written
    as its text there, then its tail.
    """
    return common.resolve_emphasis(_inline_md_raw(elem, replace))


def _inline_md_raw(elem: ET.Element | None, replace: Mapping[ET.Element, str] | None = None) -> str:
    """:func:`inline_to_md` with each emphasis run still between :func:`common.inline_wrap`'s sentinels."""
    if elem is None:
        return ''

    buf = []
    if elem.text:
        buf.append(elem.text)
    own_tag = common.get_tag(elem)

    for child in elem:
        tag = common.get_tag(child)
        if replace is not None and child in replace:
            buf.append(replace[child])
        # A formula or graphic renders from the element itself; its inner Markdown only as a fallback.
        elif tag == 'inline-formula':
            buf.append(_render_inline_formula(child) or _inline_md_raw(child, replace))
        elif tag in ('inline-graphic', 'graphic', 'media'):
            buf.append(common.norm_ws(_render_graphic(child, 0).replace('\n', ' ')))
        elif tag in _BARE_MATH_TAGS:
            buf.append(_bare_math_md(child))
        else:
            inner = _inline_md_raw(child, replace)

            # Shared inline typographic leaves (italic/bold/sup/sub/underline/
            # monospace/strike). JATS tag names line up 1:1 with the canonical
            # keys, so no remapping is needed. monospace → backtick code span
            # doubles as the markdown convention for variable names, paths, etc.
            wrapped = common.inline_wrap(tag, inner)
            if wrapped is not None:
                buf.append(wrapped)
            elif tag == 'break':
                buf.append('<br>')
            elif tag in ('sc', 'overline', 'roman', 'sans-serif', 'ruby'):
                # These are font-family / typographic hints with no markdown
                # equivalent worth emitting (sc = small caps, overline = bar
                # above, etc.). Preserve the text content; drop the styling.
                buf.append(inner)
            elif tag == 'xref':
                buf.append(_xref_md(child, inner, in_sup=own_tag == 'sup'))
            elif tag == 'institution-id':
                # A funder's registry identifier beside its name: an id, not text, and flush against the name.
                pass
            elif tag == 'ext-link':
                href = common.xlink_href(child)
                link_type = child.get('ext-link-type', '')
                if href.startswith(('http://', 'https://', 'ftp://')):
                    buf.append(f'[{inner or href}]({href})')
                elif href and link_type in _EXT_LINK_RESOLVERS:
                    # Accession number — resolve via the per-database URL
                    # template. PMC encodes "pmc:entrez-protein" / "pdb" /
                    # "uniprot" / etc. with the bare accession in xlink:href.
                    resolved = _EXT_LINK_RESOLVERS[link_type].format(href)
                    buf.append(f'[{inner or href}]({resolved})')
                else:
                    buf.append(inner or href)
            else:
                buf.append(inner)

        if child.tail:
            buf.append(child.tail)

    return common.norm_ws(''.join(buf))


# ---------------------------------------------------------------------------
# Front matter
# ---------------------------------------------------------------------------


def _title_group_heading(title_group: ET.Element, title_tag: str) -> str:
    """Compose heading text from a <title-group>: its label, the title, then each <subtitle>.

    ``title_tag`` names the group's main title — ``article-title`` in JATS,
    ``title`` in BITS. A subtitle follows the preceding text after a colon
    unless that text already ends in one of ``.?!:`` (judged on the source
    text, so inline markup does not hide the punctuation).
    """
    title_el = title_group.find(title_tag)
    text = inline_to_md(title_el).strip()
    tail = common.flat_text(title_el)
    for subtitle_el in title_group.findall('subtitle'):
        subtitle = inline_to_md(subtitle_el).strip()
        if not subtitle:
            continue
        sep = '' if tail.endswith(('.', '?', '!', ':')) else ':'
        text = f'{text}{sep} {subtitle}' if text else subtitle
        tail = common.flat_text(subtitle_el)
    label = common.flat_text(title_group.find('label'))
    return f'{label} {text}'.strip()


def _affiliations(ameta: ET.Element) -> list[tuple[ET.Element, ET.Element | None]]:
    """Every affiliation beneath <article-meta> in document order, with the <contrib> it sits in directly, if any.

    JATS places an <aff> in <article-meta>, in a <contrib-group> or in a
    <contrib>. An <aff-alternatives> is one affiliation, given in several
    languages by the <aff>s inside it.
    """
    found: list[tuple[ET.Element, ET.Element | None]] = []

    def walk(parent: ET.Element) -> None:
        for child in parent:
            if common.get_tag(child) in ('aff', 'aff-alternatives'):
                found.append((child, parent if common.get_tag(parent) == 'contrib' else None))
            else:
                walk(child)

    walk(ameta)
    return found


def _cited_aff_ids(contrib: ET.Element) -> list[str]:
    """The ids of the affiliations a <contrib>'s own ``<xref ref-type="aff">`` children cite."""
    return [rid for x in contrib.findall("xref[@ref-type='aff']") if (rid := x.get('rid', ''))]


def _affiliation_label(aff: ET.Element) -> str:
    """An affiliation's own marker: its <label>, or a <sup> standing for one (Frontiers); ``''`` if it has neither."""
    if common.get_tag(aff) == 'aff-alternatives':
        return next((label for alt in aff.findall('aff') if (label := _affiliation_label(alt))), '')
    label = common.flat_text(aff.find('label'))
    if not label and (sup := aff.find('sup')) is not None:
        label = common.flat(sup.text)
    return label


def _affiliation_text(aff: ET.Element) -> str:
    """An affiliation's text without its marker and without registry identifiers (ROR, GRID, ISNI).

    The texts of an <aff-alternatives> are joined by `` / ``.
    """
    if common.get_tag(aff) == 'aff-alternatives':
        return ' / '.join(text for alt in aff.findall('aff') if (text := _affiliation_text(alt)))
    text_parts = [common.flat(aff.text)]
    for child in aff:
        ctag = common.get_tag(child)
        if ctag == 'institution-wrap':
            text_parts.append(common.flat(child.text))
            for sub in child:
                if common.get_tag(sub) == 'institution':
                    text_parts.append(inline_to_md(sub).strip())
                text_parts.append(common.flat(sub.tail))
        elif ctag not in {'label', 'sup', 'institution-id'}:
            text_parts.append(inline_to_md(child).strip())
        text_parts.append(common.flat(child.tail))
    return ' '.join(t for t in text_parts if t)


def render_front(front: ET.Element) -> str:  # noqa: C901, PLR0912, PLR0915
    jmeta = front.find('journal-meta')
    ameta = front.find('article-meta')
    if ameta is None:
        # Every JATS article has <article-meta>; without it there's nothing
        # to render in the front matter beyond the bare journal title.
        return ''
    parts: list[str] = []

    # --- Title ---
    title_group = ameta.find('title-group')
    parts.append(_heading(1, _title_group_heading(title_group, 'article-title') if title_group is not None else ''))

    # --- Authors ---
    # Only look at top-level author contribs: direct children of any
    # <contrib-group> child of <article-meta>, plus any <contrib> children
    # of <article-meta> itself. A descendant search (.//contrib) would
    # also pull in nested consortium members (e.g. gnomAD's 112-author
    # Genome Aggregation Database Consortium), which we'd then render
    # twice — once as a member, once concatenated into the consortium
    # author entry's text content.
    contribs: list[ET.Element] = []
    for cg in ameta.findall('contrib-group'):
        contribs.extend(cg.findall("contrib[@contrib-type='author']"))
    contribs.extend(ameta.findall("contrib[@contrib-type='author']"))
    editors: list[ET.Element] = []
    for cg in ameta.findall('contrib-group'):
        editors.extend(cg.findall("contrib[@contrib-type='editor']"))

    affs = _affiliations(ameta)
    aff_map = {aff_id: aff for aff, _ in affs if (aff_id := aff.get('id'))}
    # An author's affiliations: those its <xref>s cite, and those inside its <contrib>.
    owned_by = {aff: owner for aff, owner in affs if owner is not None}
    author_set = set(contribs)
    of_authors = {aff for aff, owner in owned_by.items() if owner in author_set}
    of_authors.update(aff_map[rid] for c in contribs for rid in _cited_aff_ids(c) if rid in aff_map)
    editor_set = set(editors)
    of_editors_only = {aff for aff, owner in owned_by.items() if owner in editor_set}
    of_editors_only.update(aff_map[rid] for c in editors for rid in _cited_aff_ids(c) if rid in aff_map)
    of_editors_only -= of_authors

    # Some publishers (BMC Genome Biology, e.g. PMC4302049) ship <aff>s with
    # no <label> or <sup>, and <xref ref-type="aff"> with empty text,
    # expecting the consumer to number the authors' affiliations in document
    # order. An unlabelled affiliation inside a <contrib> whose text repeats
    # an earlier one's (the same institution given in two <contrib>s) takes
    # that one's number.
    aff_text = {aff: _affiliation_text(aff) for aff, _ in affs}
    aff_marker: dict[ET.Element, str] = {}
    numbered: dict[str, str] = {}
    n = 0
    for aff, owner in affs:
        if aff not in of_authors:
            aff_marker[aff] = _affiliation_label(aff)
            continue
        label = _affiliation_label(aff)
        if not label and owner is not None and aff_text[aff] in numbered:
            aff_marker[aff] = numbered[aff_text[aff]]
            continue
        n += 1
        aff_marker[aff] = label or str(n)
        if not label:
            numbered[aff_text[aff]] = str(n)

    author_lines = []
    comment_parts = []
    for c in contribs:
        name = c.find('name')
        collab = c.find('collab')
        if name is not None:
            sn = common.flat(name.findtext('surname'))
            gn = common.flat(name.findtext('given-names'))
            full = f'{gn} {sn}'.strip()
        elif collab is not None:
            # The collab's lead text is the consortium name; nested
            # <contrib-group> holds individual members which we drop here.
            full = common.flat(collab.text)
            if not full:
                full = common.flat_text(collab)
        else:
            full = common.flat_text(c)

        # Affiliation markers: prefer the xref's own text (the rendered
        # marker in PLOS-style JATS); fall back to the linked <aff>'s
        # <label> when the xref is self-closing or carries only
        # whitespace (a pretty-printing artefact, not a spec issue).
        aff_refs = []
        # Treat <xref ref-type="author-notes"> the same as
        # ref-type="aff": both attach a superscript marker to the
        # author name. Used by some publishers for current-address /
        # present-address footnotes. An <aff> inside the <contrib> is
        # marked where it sits.
        for x in c:
            if x in owned_by:
                if (marker := aff_marker[x]) and marker not in aff_refs:
                    aff_refs.append(marker)
                continue
            rt = x.get('ref-type', '')
            if common.get_tag(x) != 'xref' or rt not in ('aff', 'author-notes'):
                continue
            # The marker can be in xref.text directly OR wrapped in a
            # <sup> child (some Oxford journals use <xref><sup>2</sup></xref>).
            marker = common.flat_text(x)
            if not marker and rt == 'aff':
                aff = aff_map.get(x.get('rid', ''))
                if aff is not None:
                    marker = aff_marker[aff]
            if marker:
                aff_refs.append(marker)
        # JATS Archiving's <contrib> content model allows <email> both
        # as a direct child and inside <address>. Descendant search
        # picks up both encodings.
        email_el = c.find('.//email')
        email = common.flat(email_el.text) if email_el is not None else ''
        # Two ways to mark corresponding authors per the spec: a
        # corresp="yes" attribute on the <contrib>, or an
        # <xref ref-type="corresp"> pointing to <author-notes>/<corresp>.
        # An author can satisfy either; recognise both.
        is_corresp = c.get('corresp') == 'yes' or c.find("xref[@ref-type='corresp']") is not None
        corresp = '\\*' if is_corresp else ''

        # Join all affiliation markers into a single <sup>1,2</sup> with
        # comma separation rather than emitting <sup>1</sup><sup>2</sup>,
        # which renders visually as the number "12" — fusing two
        # distinct affiliation references into one bogus marker.
        sup_str = f'<sup>{",".join(aff_refs)}</sup>' if aff_refs else ''
        email_str = f' <{email}>' if email else ''
        author_lines.append(f'{full}{corresp}{sup_str}{email_str}')
        # A disclosure or a note on this author alone.
        for comment in c.findall('author-comment'):
            blocks = _render_content(comment, 2, skip=frozenset({'title'}))
            head = ' '.join(t for t in (full, inline_to_md(comment.find('title')).strip()) if t)
            if blocks and blocks[0][0] == 'p':
                blocks = [('p', f'**{head}** {blocks[0][1]}'), *blocks[1:]]
            elif blocks:
                blocks = [('p', f'**{head}**'), *blocks]
            comment_parts.extend(md for _, md in blocks)

    parts.append(', '.join(author_lines))
    if any(c.get('corresp') == 'yes' or c.find("xref[@ref-type='corresp']") is not None for c in contribs):
        parts.append('\\* Corresponding author')

    # --- Affiliations ---
    # Every affiliation once, in document order; an editor's renders on the editor's line instead.
    aff_lines: list[str] = []
    for aff, _ in affs:
        if aff in of_editors_only:
            continue
        marker = aff_marker[aff]
        line = f'<sup>{marker}</sup> {aff_text[aff]}' if marker else aff_text[aff]
        if line not in aff_lines:
            aff_lines.append(line)
    parts.append('\n'.join(aff_lines))
    parts.extend(comment_parts)

    # --- Editors ---
    if editors:
        editor_lines = []
        for c in editors:
            name = c.find('name')
            if name is not None:
                sn = common.flat(name.findtext('surname'))
                gn = common.flat(name.findtext('given-names'))
                full = f'{gn} {sn}'.strip()
            else:
                full = common.flat_text(c)
            role = common.flat(c.findtext('role')) or 'Editor'
            editor_affs = [aff_map[rid] for rid in _cited_aff_ids(c) if rid in aff_map]
            editor_affs.extend(aff for aff, owner in owned_by.items() if owner is c and aff not in editor_affs)
            line = f'**{role}:** {full}'
            if editor_affs:
                line += ', ' + '; '.join(aff_text[aff] for aff in editor_affs)
            editor_lines.append(line)
        parts.append('\n'.join(editor_lines))

    # --- Author notes (corresp emails, fn-typed metadata) ---
    notes = ameta.find('author-notes')
    if notes is not None:
        notes_lines = []
        for child in notes:
            tag = common.get_tag(child)
            if tag == 'corresp':
                # The corresp body is mixed content with <email> children.
                # Render inline so emails appear as text and any prose
                # ("To whom correspondence should be addressed.") is kept.
                text = inline_to_md(child).strip()
                if text:
                    notes_lines.append(text)
            elif tag == 'p':
                # A note with no footnote around it: "These authors contributed equally."
                notes_lines.extend(md for _, md in _render_content(child, 2))
            elif tag == 'fn':
                fn_type = child.get('fn-type', '')
                fn_text = ' '.join(inline_to_md(p).strip() for p in child.findall('p')).strip()
                if not fn_text:
                    fn_text = inline_to_md(child).strip()
                if fn_text:
                    # SPEC DEVIATION: Frontiers reuses
                    # fn-type="edited-by" for "Reviewed by:" footnotes
                    # too. JATS only defines edited-by as "the role of
                    # an editor" — there is no reviewed-by fn-type
                    # value. The body text is self-labelling, so skip
                    # our own fn-type prefix to avoid mislabeling.
                    plain = fn_text.lstrip('*_ ')
                    has_inline_label = ':' in plain[:32] and plain[: plain.find(':')].strip().lower() in {
                        'edited by',
                        'reviewed by',
                        'edited',
                        'reviewed',
                        'received',
                        'accepted',
                        'published',
                        'deceased',
                        'current address',
                        'present address',
                        'correspondence',
                    }
                    if fn_type and not has_inline_label:
                        notes_lines.append(f'**{_FN_TYPE_LABELS.get(fn_type, fn_type)}:** {fn_text}')
                    else:
                        notes_lines.append(fn_text)
        if notes_lines:
            parts.append('\n'.join(notes_lines))

    # --- Journal & article IDs ---
    jname = common.flat(jmeta.findtext('.//journal-title')) if jmeta is not None else ''
    issn = common.flat(jmeta.findtext('issn')) if jmeta is not None else ''
    pmcid = common.flat(ameta.findtext("article-id[@pub-id-type='pmcid']"))
    pmid = common.flat(ameta.findtext("article-id[@pub-id-type='pmid']"))
    doi = common.flat(ameta.findtext("article-id[@pub-id-type='doi']"))

    # Publication dates
    epub = ameta.find("pub-date[@pub-type='epub']")
    date_parts = []
    if epub is not None:
        y = common.flat(epub.findtext('year'))
        m = common.flat(epub.findtext('month'))
        d = common.flat(epub.findtext('day'))
        date_parts = [x for x in [y, m.zfill(2) if m else '', d.zfill(2) if d else ''] if x]

    vol = common.flat(ameta.findtext('volume'))
    issue = common.flat(ameta.findtext('issue'))
    fpage = common.flat(ameta.findtext('fpage'))
    lpage = common.flat(ameta.findtext('lpage'))
    pages = f'{fpage}–{lpage}' if fpage and lpage else fpage

    # Article subject / category (e.g. "Research Article", "Plant Science /
    # Review Article"). Some publishers (Frontiers) print this at the top
    # of page 1 alongside the journal title.
    cats = ameta.find('article-categories')
    cat_subjects: list[str] = []
    if cats is not None:
        for sg in cats.findall('subj-group'):
            cat_subjects.extend(
                subject for s in sg.iter() if common.get_tag(s) == 'subject' and (subject := common.flat(s.text))
            )

    meta_lines = []
    if cat_subjects:
        meta_lines.append(f'**Article type:** {" / ".join(cat_subjects)}')
    meta_lines.append(f'**Journal:** {jname}' + (f' (ISSN {issn})' if issn else ''))
    if date_parts:
        meta_lines.append(f'**Published:** {"-".join(date_parts)}')
    if vol or pages or issue:
        vol_line = f'**Volume:** {vol}'
        if issue:
            vol_line += f'({issue})'
        if pages:
            vol_line += f', p. {pages}'
        meta_lines.append(vol_line)
    if doi:
        meta_lines.append(f'**DOI:** [{doi}](https://doi.org/{doi})')
    if pmid:
        meta_lines.append(f'**PMID:** {pmid}')
    if pmcid:
        meta_lines.append(f'**PMCID:** {pmcid}')

    # History
    history = ameta.find('history')
    if history is not None:
        for date in history.findall('date'):
            dtype = date.get('date-type', '')
            y = common.flat(date.findtext('year'))
            m = common.flat(date.findtext('month'))
            d = common.flat(date.findtext('day'))
            dparts = [x for x in [y, m.zfill(2) if m else '', d.zfill(2) if d else ''] if x]
            if dparts:
                meta_lines.append(f'**{dtype.capitalize()}:** {"-".join(dparts)}')

    # Copyright + license
    copyright_stmt = common.flat(ameta.findtext('.//copyright-statement'))
    if copyright_stmt:
        meta_lines.append(f'**License:** {copyright_stmt}')
    # The full license text usually lives in <license>/<license-p>; render
    # those separately so CC clauses don't get truncated to the bare
    # copyright statement.
    for license_el in ameta.findall('.//license'):
        href = license_el.get(f'{{{common.XLINK_NS}}}href') or license_el.get('href') or ''
        for lp in license_el.findall('license-p'):
            txt = inline_to_md(lp).strip()
            if txt:
                meta_lines.append(txt)
        if href and not any(href in line for line in meta_lines):
            meta_lines.append(f'License: [{href}]({href})')

    parts.append('\n'.join(meta_lines))

    # --- Abstracts ---
    # Articles often have multiple <abstract> elements: the default plus
    # publisher-specific variants like abstract-type="synopsis" (PLOS
    # Genetics) or "summary" (PMC author-summary). Render each.
    # A <trans-abstract> is the abstract in another language; for a paper not written in English it is the English one.
    for abstract in [*ameta.findall('abstract'), *ameta.findall('trans-abstract')]:
        parts.append(render_abstract(abstract))

    # --- Keywords ---
    # <kwd-group> (typically Frontiers, BMC) lists author-supplied keywords.
    # Render as a "**Keywords:** a, b, c" line per group. Multiple groups
    # may exist for different languages — keep them all.
    kw_lines = []
    for kg in ameta.findall('kwd-group'):
        kwds = [kwd for k in kg.findall('kwd') if (kwd := common.flat(k.text))]
        if not kwds:
            continue
        gtitle = common.flat(kg.findtext('title')) or 'Keywords'
        kw_lines.append(f'**{gtitle}:** {", ".join(kwds)}')
    if kw_lines:
        parts.append('\n'.join(kw_lines))

    # --- Funding (structured) ---
    funding_group = ameta.find('funding-group')
    funding = render_funding_group(funding_group) if funding_group is not None else ''
    if funding:
        parts.append(funding)

    # --- Front-matter notes ---
    # <notes> beside <article-meta>: author contributions, data availability, a note added in proof.
    parts.extend(md for notes in front.findall('notes') if (md := render_sec(notes, 2)))

    return '\n\n'.join(parts)


def render_funding_group(fg: ET.Element) -> str:
    """Render <funding-group> as a Funding section with one bullet per <award-group>.

    Each bullet pulls the funder name from <funding-source> (preferring the
    inner <institution> text over an institution-id URI), the award IDs, and
    any named recipients.
    """
    if fg is None:
        return ''
    awards = fg.findall('award-group')
    statements = [text for st in fg.findall('funding-statement') if (text := inline_to_md(st).strip())]
    if not awards and not statements:
        return ''

    lines = [_heading(2, 'Funding')]
    for ag in awards:
        # Funding source: prefer plain text, then <institution>, then any
        # nested text (skipping institution-id URIs).
        src = ag.find('funding-source')
        funder = ''
        if src is not None:
            inst = src.find('.//institution')
            if inst is not None:
                funder = common.flat_text(inst)
            if not funder:
                funder = common.flat(src.text) or common.flat(
                    ''.join(t for sub in src for t in sub.itertext() if common.get_tag(sub) != 'institution-id')
                )

        # Award IDs (typically grant numbers).
        ids = [award_id for a in ag.findall('award-id') if (award_id := common.flat(a.text))]

        # Recipients.
        recipients = []
        for prr in ag.findall('principal-award-recipient'):
            for n in prr.findall('name'):
                sn = common.flat(n.findtext('surname'))
                gn = common.flat(n.findtext('given-names'))
                full = f'{gn} {sn}'.strip()
                if full:
                    recipients.append(full)
            if not prr.findall('name'):
                txt = common.flat_text(prr)
                if txt:
                    recipients.append(txt)

        bits = []
        if funder:
            bits.append(funder)
        if ids:
            bits.append('Award IDs: ' + ', '.join(ids))
        if recipients:
            bits.append('Recipients: ' + ', '.join(recipients))
        if bits:
            lines.append('- ' + ' — '.join(bits))

    if statements:
        # The funder's sentence as the authors wrote it, which may be all a funding-group holds.
        lines.extend(['', *statements] if len(lines) > 1 else statements)
    if len(lines) == 1:
        return ''
    return '\n'.join(lines)


def render_abstract(abstract: ET.Element, level: int = 2) -> str:
    # Heading: prefer the abstract's own <title>; fall back to a label
    # derived from abstract-type (e.g. "Author Summary"); else "Abstract".
    title_el = abstract.find('title')
    if title_el is not None:
        heading = inline_to_md(title_el).strip()
    else:
        atype = abstract.get('abstract-type', '')
        heading = {
            'summary': 'Author Summary',
            'synopsis': 'Synopsis',
            'graphical': 'Graphical Abstract',
            'toc': 'Table of Contents',
            'web-summary': 'Web summary',
            'executive-summary': 'Executive Summary',
            'precis': 'Précis',
        }.get(atype, 'Translated abstract' if common.get_tag(abstract) == 'trans-abstract' else 'Abstract')
    lines = [_heading(level, heading)]
    lines.extend(md for _, md in _render_content(abstract, level, skip=_LABEL_AND_TITLE, overrides=_ABSTRACT_BLOCKS))
    return '\n\n'.join(lines)


# Some publishers (Springer/BMC) append an auto-generated <sec
# title="Electronic supplementary material"> footer with template boilerplate
# that doesn't exist in the published PDF. The DOI link it carries is already
# covered by the article-meta DOI line, so the whole sub-sec is skipped.
_SKIPPED_ABSTRACT_SEC_TITLES = frozenset({'electronic supplementary material', 'supplementary material'})


def _render_abstract_sec(sec: ET.Element, level: int) -> str:
    """Render a structured abstract's <sec>: its title in bold, not as a heading, then its blocks; sub-sections alike.

    Returns ``''`` for the auto-generated supplementary-material footer (:data:`_SKIPPED_ABSTRACT_SEC_TITLES`).
    """
    title = sec.find('title')
    title_text = inline_to_md(title).strip()
    if title_text.lower() in _SKIPPED_ABSTRACT_SEC_TITLES:
        return ''
    sec_id = sec.get('id', '')
    anchor = f'<a id="{sec_id}"></a>\n' if sec_id else ''
    lines = []
    if title is not None:
        lines.append(f'{anchor}**{title_text}**')
    elif sec_id:
        lines.append(anchor.rstrip())
    lines.extend(md for _, md in _render_content(sec, level, skip=_LABEL_AND_TITLE, overrides=_ABSTRACT_BLOCKS))
    return '\n\n'.join(lines)


# Inside an abstract a <sec> is a bold-titled run of paragraphs, not a heading.
_ABSTRACT_BLOCKS: Mapping[str, Callable[[ET.Element, int], str]] = {'sec': _render_abstract_sec}


# ---------------------------------------------------------------------------
# Body
# ---------------------------------------------------------------------------


def render_body(body: ET.Element, level: int = 2) -> str:
    """Render <body>: its sections and (BITS) nested <book-part>s head at ``level``; other blocks render in place."""
    return '\n\n'.join(md for _, md in _render_content(body, level - 1))


def render_sec(sec: ET.Element, level: int = 2) -> str:
    """Render <sec> headed at ``level``: its label and title as the heading, then its blocks in document order.

    A <ref-list> nested in the section is headed against the section's
    title, see :func:`_render_ref_list_in_sec`.
    """
    parts = []

    title = sec.find('title')
    title_md = inline_to_md(title).strip()
    label = common.flat_text(sec.find('label'))
    sec_id = sec.get('id', '')
    if title is not None or label:
        anchor = f'<a id="{sec_id}"></a>\n' if sec_id else ''
        parts.append(f'{anchor}{_heading(level, " ".join(t for t in (label, title_md) if t))}')
    elif sec_id:
        # Untitled section with an id (e.g. a wrapper around supplementary
        # materials). Emit just the anchor so cross-references resolve.
        parts.append(f'<a id="{sec_id}"></a>')

    def ref_list_in_sec(ref_list: ET.Element, ref_level: int) -> str:
        return _render_ref_list_in_sec(ref_list, ref_level, title_md)

    blocks = _render_content(sec, level, skip=_LABEL_AND_TITLE, overrides={'ref-list': ref_list_in_sec})
    parts.extend(md for _, md in blocks)
    return '\n\n'.join(part for part in parts if part)


def render_boxed_text(box: ET.Element, level: int = 2) -> str:
    """Render <boxed-text> as a fenced quote block (sidebar / callout).

    The label and the caption's title head the quote in bold; the caption's
    paragraphs lead its body. ``level`` is the enclosing section's heading
    level; the box's own sections head one level below it.
    """
    box_id = box.get('id', '')
    caption = box.find('caption')
    caption_title = caption.find('title') if caption is not None else None
    title = ' '.join(t for t in (inline_to_md(box.find('label')).strip(), inline_to_md(caption_title).strip()) if t)
    body_parts = (
        [md for _, md in _render_content(caption, level, skip=frozenset({'title'}))] if caption is not None else []
    )
    body_parts.extend(md for _, md in _render_content(box, level, skip=frozenset({'label', 'caption'})))
    body = '\n\n'.join(body_parts)
    # Indent each line with "> " so the box renders as a markdown
    # blockquote — the closest native equivalent to a sidebar callout.
    quoted = '\n'.join('> ' + line for line in body.splitlines())
    head = f'<a id="{box_id}"></a>\n' if box_id else ''
    if title:
        return head + f'> **{title}**\n>\n{quoted}'.rstrip()
    return head + quoted


def render_disp_quote(q: ET.Element, level: int = 2) -> str:
    """Render <disp-quote> as a blockquote: label and title in bold, then the blocks, then each <attrib>."""
    head = ' '.join(t for t in (common.flat_text(q.find('label')), inline_to_md(q.find('title')).strip()) if t)
    body_parts = [f'**{head}**'] if head else []
    body_parts.extend(md for _, md in _render_content(q, level, skip=frozenset({'label', 'title', 'attrib'})))
    body_parts.extend(f'— {inline_to_md(attrib).strip()}' for attrib in q.findall('attrib'))
    body = '\n\n'.join(body_parts)
    return '\n'.join('> ' + line for line in body.splitlines())


def render_code_block(el: ET.Element) -> str:
    """Render <code> or <preformat> as a fenced code block."""
    text = ''.join(el.itertext())
    # JATS allows a language attribute on <code>; emit it as the fence info.
    lang = el.get('language', '') or el.get('code-type', '')
    return f'```{lang}\n{text.rstrip()}\n```'


def render_statement(s: ET.Element, level: int = 2) -> str:
    """Render <statement> (theorem, axiom, definition...) as a labelled block: ``**label title** body``."""
    label = common.flat_text(s.find('label'))
    title = inline_to_md(s.find('title')).strip()
    blocks = _render_content(s, level, skip=_LABEL_AND_TITLE)
    head = ' '.join(b for b in (label, title) if b)
    if head:
        # The head joins an opening paragraph; a fence or table cannot follow it on one line.
        if blocks and blocks[0][0] == 'p':
            blocks = [('p', f'**{head}** {blocks[0][1]}'), *blocks[1:]]
        else:
            blocks = [('p', f'**{head}**'), *blocks]
    return '\n\n'.join(md for _, md in blocks)


def render_def_list(dl: ET.Element, level: int = 2) -> str:
    """Render <def-list> as a bullet list, one ``- **term** — definition`` entry per <def-item>.

    The list's <title>, and its <term-head>/<def-head> column headings, lead
    in bold. A definition's blocks render in document order
    (:func:`_render_content`): the first joins the term line, the rest stack
    under it. A nested <def-list> follows the entries, indented under them.
    """
    heads = ' — '.join(
        t for t in (inline_to_md(dl.find('term-head')).strip(), inline_to_md(dl.find('def-head')).strip()) if t
    )
    lead = [f'**{t}**' for t in (inline_to_md(dl.find('title')).strip(), heads) if t]
    entries = []
    for child in dl:
        tag = common.get_tag(child)
        if tag == 'def-item':
            term = ' '.join(
                t for t in (common.flat_text(child.find('label')), inline_to_md(child.find('term')).strip()) if t
            )
            blocks = [block for defn in child.findall('def') for block in _render_content(defn, level)]
            if term or blocks:
                entries.append(common.definition_item(term, blocks))
        elif tag == 'def-list':
            # Under preceding entries it is their sub-list; opening the list it is a plain grouping.
            # A titled sub-list opens with a paragraph, which must not lazily continue the entry above.
            nested = render_def_list(child, level)
            if nested and entries:
                entries.append(('\n' if not nested.startswith('- ') else '') + textwrap.indent(nested, '  '))
            elif nested:
                entries.append(nested)
    body = '\n'.join(entries)
    return '\n\n'.join([*lead, body]) if body else ''


# What a <supplementary-material> or <fig> renders itself: the rest of its children are content.
_FLOAT_OWN_CHILDREN = frozenset({'label', 'caption', 'media', 'graphic', 'alternatives', 'alt-text', 'long-desc'})


def render_supplementary(sm: ET.Element, level: int = 2) -> str:
    """Render a <supplementary-material> entry: anchor + label + caption + link, then any content it holds inline."""
    sm_id = sm.get('id', '')

    # The asset can sit in either <media> (xlink:href to a file) or a
    # nested <graphic>/<inline-graphic>. <media> is the JATS norm for
    # supplementary data.
    media = sm.find('media')
    if media is None:
        media = sm.find('.//graphic')
    href = common.xlink_href(media) if media is not None else ''

    # Some publishers label and caption the <media>, not the <supplementary-material> around it.
    label = common.flat_text(sm.find('label'))
    caption_md = _caption_text(sm.find('caption'))
    if media is not None:
        label = label or common.flat_text(media.find('label'))
        caption_md = caption_md or _caption_text(media.find('caption'))

    lines = []
    if sm_id:
        lines.append(f'<a id="{sm_id}"></a>')
    head = f'**{label}**' if label else '**Supplementary material**'
    if href:
        head = f'{head} — [download]({href})'
    lines.append(head)
    if caption_md:
        lines.append(caption_md)
    # Some publishers put a supplementary table in the article itself, as a <table-wrap> in here.
    lines.extend(md for _, md in _render_content(sm, level, skip=_FLOAT_OWN_CHILDREN))
    return '\n\n'.join(lines)


# Children that describe their container rather than being its content;
# excluded from every block walk by name, never by falling through.
_METADATA_TAGS = frozenset({'sec-meta', 'permissions', 'object-id'})
_LABEL_AND_TITLE = frozenset({'label', 'title'})


def _render_content(
    el: ET.Element,
    level: int,
    skip: frozenset[str] = frozenset(),
    overrides: Mapping[str, Callable[[ET.Element, int], str]] | None = None,
) -> list[common.BlockFragment]:
    """Render ``el``'s content in document order as ``(tag, markdown)`` block fragments.

    A child with a block renderer (``_BLOCK_RENDERERS``, or the caller's
    ``overrides`` by tag) contributes its rendering under its own tag, a <p>
    child its own fragments, and each run of text and inline children
    between blocks one paragraph fragment tagged ``p``. Children in ``skip``
    are the caller's (a label or title it renders itself) and metadata
    children are not content; any other child is inline content, so nothing
    is dropped. Empty fragments are omitted.

    ``level`` is the heading level of the section enclosing ``el``: a nested
    <sec> heads one below it.
    """
    fragments: list[common.BlockFragment] = []
    run: list[ET.Element] = [common.text_carrier(el.text)]

    def flush() -> None:
        synth = ET.Element('p')
        synth.extend(run)
        text = common.flat(inline_to_md(synth))
        if text.strip():  # ASCII-trimmed for output; a run of NBSPs alone is not a paragraph
            fragments.append(('p', text))

    for child in el:
        tag = common.get_tag(child)
        if tag in skip or tag in _METADATA_TAGS:
            run.append(common.text_carrier(child.tail))
        elif tag == 'p':
            flush()
            fragments.extend(_render_content(child, level))
            run = [common.text_carrier(child.tail)]
        elif (render_block := (overrides or {}).get(tag) or _BLOCK_RENDERERS.get(tag)) is not None:
            flush()
            md = render_block(child, level)
            if md:
                fragments.append((tag, md))
            run = [common.text_carrier(child.tail)]
        else:
            run.append(child)
    flush()
    return fragments


def render_p(p: ET.Element, level: int = 2) -> list[str]:
    """Render a <p>, lifting block-level children to standalone fragments.

    JATS Archiving's <p> content model permits <fig>, <table-wrap>,
    <list>, <disp-formula>, <boxed-text>, <code>, etc. as direct
    children — common when a publisher wants the float to anchor at
    its first textual reference. Returning a list of fragments lets
    the caller join them at paragraph granularity instead of inlining
    the float's caption text into the surrounding paragraph. ``level``
    is the enclosing section's heading level, which a lifted
    <boxed-text> nests its sections below.
    """
    return [md for _, md in _render_content(p, level)]


def render_fig(fig: ET.Element) -> str:
    fig_id = fig.get('id', '')
    label = common.flat_text(fig.find('label'))

    # JATS <fig> permits multiple <graphic> children, one per panel
    # (a, b, c, ...). Emit one image link per panel. Some publishers
    # additionally wrap them in <alternatives> alongside thumbnails or
    # alternative formats; fall through to that if no direct child
    # <graphic> is present.
    graphics = list(fig.findall('graphic'))
    if not graphics:
        alts = fig.find('alternatives')
        if alts is not None:
            graphics = list(alts.findall('graphic'))

    caption_md = _caption_text(fig.find('caption'))
    # <object-id pub-id-type="doi"> often carries a figure-specific DOI
    # in PMC content. Surface it as a trailing markdown link.
    doi_link = _object_id_doi_link(fig)
    if doi_link:
        caption_md = (caption_md + ' ' + doi_link).strip()

    lines = []
    if fig_id:
        lines.append(f'<a id="{fig_id}"></a>')
    if graphics:
        # The image alt-text is just the figure label (e.g. "Figure 1").
        # Inlining the caption here means it shows up twice: once as
        # truncated alt-text and once as the visible caption line below.
        for i, g in enumerate(graphics, 1):
            href = common.xlink_href(g)
            if not href:
                continue
            alt = label or 'fig'
            if len(graphics) > 1:
                alt = f'{alt} ({chr(96 + i)})'
            lines.append(f'![{alt}]({href})')
    lines.append(f'**{label}** {caption_md}'.strip())

    # eLife and others nest figure supplements as <fig> descendants of
    # the parent <fig> (typically inside its trailing <p> children).
    # Recurse so each supplement gets its own anchor and caption.
    for nested in fig.iter('fig'):
        if nested is fig:
            continue
        lines.append('')
        lines.append(render_fig(nested))
    # A figure whose panel is a table carries it as a <table-wrap> child.
    for table_wrap in fig.findall('table-wrap'):
        lines.append('')
        lines.append(render_table_wrap(table_wrap))
    for extra in _float_extras(fig, 2):
        lines.append('')
        lines.append(extra)
    return '\n'.join(lines)


def _float_extras(float_el: ET.Element, level: int) -> list[str]:
    """What a <fig> or <table-wrap> says beside its label, caption and body: an attribution, a note, a second caption.

    A <p> holding a nested <fig> is left to the figure's own walk of its supplements.
    """
    extras = []
    for child in float_el:
        tag = common.get_tag(child)
        if tag in ('attrib', 'abstract') or (tag == 'p' and child.find('.//fig') is None):
            text = common.flat(' '.join(md for _, md in _render_content(child, level)))
            if text:
                extras.append(text)
    return extras


def _render_graphic(g: ET.Element, _level: int) -> str:
    """Render a <graphic>, <inline-graphic> or <media>: anchor, image (a link for <media>), then its label and caption.

    The <alt-text> is the image's alt. Publishers attach supplementary files as
    a labelled, captioned <media> inside a paragraph, so the label and caption
    are content, not decoration.
    """
    href = common.xlink_href(g)
    alt = common.flat_text(g.find('alt-text')) or common.get_tag(g)
    gid = g.get('id', '')
    label = common.flat_text(g.find('label'))
    caption_md = _caption_text(g.find('caption'))
    lines = []
    if gid:
        lines.append(f'<a id="{gid}"></a>')
    if href:
        lines.append(f'[{alt}]({href})' if common.get_tag(g) == 'media' else f'![{alt}]({href})')
    if label or caption_md:
        lines.append(f'**{label}** {caption_md}'.strip() if label else caption_md)
    return '\n'.join(lines)


def _render_group(group: ET.Element, level: int) -> str:
    """Render a <fig-group>, <table-wrap-group> or <disp-formula-group>: its label and caption head the members."""
    label = common.flat_text(group.find('label'))
    head = ' '.join(t for t in (f'**{label}**' if label else '', _caption_text(group.find('caption'))) if t)
    members = [md for _, md in _render_content(group, level, skip=frozenset({'label', 'caption'}))]
    return '\n\n'.join(part for part in (head, *members) if part)


def _wrap_tables(tw: ET.Element) -> list[ET.Element]:
    """The <table>s a <table-wrap> holds, in document order.

    A long table is published as several <table>s in one wrap, one per printed
    page; each is a part of the table, and all of them render. An
    <alternatives> offers one table in several forms, so it gives its first
    <table> only. A wrap with neither as a child gives the first <table>
    anywhere below it. A table matches by local name: an XHTML-namespaced
    ``xhtml:table`` or an OASIS CALS ``oasis:table`` is a table too.
    """
    tables = []
    for child in tw:
        tag = common.get_tag(child)
        if tag == 'table':
            tables.append(child)
        elif tag == 'alternatives':
            offered = next((alt for alt in child if common.get_tag(alt) == 'table'), None)
            if offered is not None:
                tables.append(offered)
    if tables:
        return tables
    nested = next((el for el in tw.iter() if el is not tw and common.get_tag(el) == 'table'), None)
    return [nested] if nested is not None else []


def render_table_wrap(tw: ET.Element, level: int = 2) -> str:
    """Render a <table-wrap>: its label and caption, each <table> it holds as a grid of its own, then its feet."""
    tw_id = tw.get('id', '')
    label = common.flat_text(tw.find('label'))

    caption_md = _caption_text(tw.find('caption'))
    doi_link = _object_id_doi_link(tw)
    if doi_link:
        caption_md = (caption_md + ' ' + doi_link).strip()

    tables = _wrap_tables(tw)
    table_md = '\n\n'.join(render_table(table, level) for table in tables)

    # JATS <table-wrap> content model lists <table> and <graphic> as
    # alternatives. Older articles (especially PLOS Genetics circa
    # 2006) typeset tables as images and ship only <graphic> with no
    # <table> markup. Fall back to an image link in that case so the
    # content isn't silently dropped — markdown can't reconstruct the
    # tabular structure from the image without an OCR step.
    image_md = ''
    if not tables:
        graphic = tw.find('graphic')
        if graphic is None:
            graphic = tw.find('.//graphic')
        if graphic is not None:
            href = common.xlink_href(graphic)
            if href:
                alt = f'{label}: {caption_md}'[:120] if caption_md else label
                image_md = f'![{alt}]({href})'

    # A wrap may hold several <table-wrap-foot>s, as it may several <table>s: one per footnote in some publishers' XML.
    feet = [child for child in tw if child.tag == 'table-wrap-foot']
    foot_md = ' '.join(part for foot in feet for part in _render_table_foot(foot, level))

    parts = []
    if tw_id:
        parts.append(f'<a id="{tw_id}"></a>')
    parts.append(f'**{label}** {caption_md}')
    if table_md:
        parts.append(table_md)
    elif image_md:
        parts.append(image_md)
    if foot_md:
        parts.append(foot_md)
    parts.extend(_float_extras(tw, level))
    return '\n\n'.join(parts)


def _render_table_foot(foot: ET.Element, level: int) -> list[str]:
    """Render a <table-wrap-foot>'s children — <fn>s, grouped or not, paragraphs, attributions — each on one line."""
    parts = []
    for child in foot:
        tag = common.get_tag(child)
        if tag == 'fn':
            parts.append(_render_table_fn(child, level))
        elif tag == 'fn-group':
            parts.append(f'**{inline_to_md(child.find("title")).strip()}**' if child.find('title') is not None else '')
            parts.extend(_render_table_fn(fn, level) for fn in child.findall('fn'))
        elif tag not in _METADATA_TAGS:
            parts.append(common.flat(' '.join(md for _, md in _render_content(child, level))))
    return [part for part in parts if part]


def _render_table_fn(fn: ET.Element, level: int) -> str:
    """A table footnote on one line, its label as a superscript marker."""
    label = common.flat_text(fn.find('label'))
    body = common.flat(' '.join(md for _, md in _render_content(fn, level, skip=frozenset({'label'}))))
    return f'<sup>{label}</sup> {body}' if label and body else body


def _span(value: str | None, default: int = 1) -> int:
    """A cell's ``colspan`` or ``rowspan`` as a count: ``default`` when absent or not a number, never negative."""
    try:
        return max(0, int(value)) if value is not None else default
    except ValueError:
        return default


def _row_groups(table: ET.Element) -> list[tuple[bool, list[ET.Element]]]:
    """A table's rows in document order, by group: ``(is a <thead>, its rows)``.

    The rows of every <thead>, <tbody> and <tfoot>, and each <tr> the table holds directly as a group of one; for a
    CALS table, the <row>s of each <tgroup>'s groups. Elements match by local name, whatever their namespace.
    """
    groups = []
    for group in table:
        tag = common.get_tag(group)
        if tag in ('tr', 'row'):
            groups.append((False, [group]))
        elif tag in ('thead', 'tbody', 'tfoot'):
            groups.append((tag == 'thead', [row for row in group if common.get_tag(row) in ('tr', 'row')]))
        elif tag == 'tgroup':
            groups.extend(_row_groups(group))
    return groups


def _render_table_in_cell(table: ET.Element, level: int) -> str:
    """A <table> inside a cell, which a GFM cell cannot hold as a grid: a line per row, its cells ``;``-separated."""
    lines = []
    for _, rows in _row_groups(table):
        for tr in rows:
            cells = [
                common.md_cell(md for _, md in _render_content(cell, level, overrides=_IN_CELL))
                for cell in tr
                if common.get_tag(cell) in ('td', 'th', 'entry')
            ]
            lines.append(' ; '.join(cells))
    return '\n'.join(lines)


_IN_CELL: Mapping[str, Callable[[ET.Element, int], str]] = {'table': _render_table_in_cell}


def render_table(table: ET.Element, level: int = 2) -> str:
    """Render a JATS <table>, or an <array>, as a GFM table: XHTML-model (thead/tbody/tr/td/th) or OASIS CALS.

    A cell's block content — several <p>s, a <list> — is laid out on one
    line with ``<br>`` separators (:func:`common.md_cell`). A CALS table
    renders each <tgroup> as a grid of its own (:func:`common.render_cals_grid`).
    """

    def render_cell(cell: ET.Element) -> str:
        return common.md_cell(md for _, md in _render_content(cell, level, overrides=_IN_CELL))

    tgroups = [child for child in table if common.get_tag(child) == 'tgroup']
    if tgroups:
        return '\n\n'.join(grid for tgroup in tgroups if (grid := common.render_cals_grid(tgroup, render_cell)))

    def get_cells_raw(tr: ET.Element, rows_left: int) -> list[tuple[str, int, int]]:
        """Return list of (content, colspan, rowspan) for each cell in a row; ``rows_left`` counts this row."""
        cells = []
        for cell in tr:
            if common.get_tag(cell) not in ('td', 'th'):
                continue
            content = render_cell(cell)
            colspan = _span(cell.get('colspan')) or 1
            # rowspan="0" spans to the end of the row group (HTML, which the JATS table model takes its cells from).
            rowspan = _span(cell.get('rowspan'), default=1) or rows_left
            cells.append((content, colspan, rowspan))
        return cells

    header_rows_raw: list[list[tuple[str, int, int]]] = []
    body_rows_raw: list[list[tuple[str, int, int]]] = []
    for is_header, rows in _row_groups(table):
        into = header_rows_raw if is_header and not body_rows_raw else body_rows_raw
        into.extend(get_cells_raw(tr, rows_left=len(rows) - i) for i, tr in enumerate(rows))

    return common.render_grid(header_rows_raw, body_rows_raw)


def render_list(lst: ET.Element, level: int = 2) -> str:
    """Render <list>: its <title> as a bold lead line, then each <list-item>'s blocks stacked under its marker.

    The marker is the item's ordinal for ``list-type="order"`` and a bullet
    otherwise, unless the item's <label> resolves to a marker of its own
    (:func:`common.list_marker`). The item's blocks render in document order
    (:func:`_render_content`) and are laid out by :func:`common.list_item`:
    a nested <list> or <def-list> becomes an indented sub-list, a later
    paragraph a continuation paragraph. ``level`` is the heading level of
    the section enclosing the list.
    """
    ordered = lst.get('list-type') == 'order'
    items = []
    for i, item in enumerate(lst.findall('list-item'), 1):
        marker, lead = common.list_marker(common.flat_text(item.find('label')), f'{i}.' if ordered else '-')
        items.append(common.list_item(marker, _render_content(item, level, skip=frozenset({'label'})), lead))
    body = '\n'.join(items)
    title = inline_to_md(lst.find('title')).strip()
    return f'**{title}**\n\n{body}' if title and body else body


def _formula_source(formula: ET.Element) -> ET.Element | None:
    """The element a formula's LaTeX is written from: its first <tex-math> with a body, else its first MathML <math>."""
    tm = formula.find('.//tex-math')
    if tm is not None and _extract_tex(tm):
        return tm
    return formula.find(f'.//{{{common.MML_NS}}}math')


def _formula_md(source: ET.Element, formula_id: str | None, display: bool) -> str:
    """The Markdown of a formula written from its <tex-math> or MathML <math> ``source``; an inline one on one line."""
    if common.get_tag(source) == 'tex-math':
        tex = _extract_tex(source) if display else common.norm_ws(_extract_tex(source))
        md = f'$${tex}$$' if display else f'${tex}$'
        return mathml.write_formula(md, source, formula_id, 'tex-math', tex, ())
    return mathml.write_mathml(source, formula_id, display)


def _formula_body(formula: ET.Element, display: bool) -> str:
    """Render the body of a formula element (display or inline).

    Walks the element looking for a representation in this preference
    order:
      1. <tex-math>           — author-authored LaTeX (preferred for
                                 fidelity to source intent).
      2. <math> (MathML)      — converted via litdown.mathml.
      3. <graphic>/<inline-graphic> — image fallback for pre-MathML
                                       publisher tooling.

    All three may co-exist inside <alternatives>; descendant search
    picks up whichever is present.
    """
    source = _formula_source(formula)
    if source is not None:
        return _formula_md(source, formula.get('id') or source.get('id'), display)
    g = formula.find('.//graphic')
    if g is None:
        g = formula.find('.//inline-graphic')
    href = common.xlink_href(g) if g is not None else ''
    if href:
        fid = formula.get('id', '')
        alt = f'eq {fid}' if fid else 'eq'
        return f'![{alt}]({href})'
    return ''


def _render_inline_formula(elem: ET.Element) -> str:
    return _formula_body(elem, display=False)


def render_formula(formula: ET.Element) -> str:
    fid = formula.get('id', '')
    anchor = f'<a id="{fid}"></a>\n' if fid else ''
    label = common.flat_text(formula.find('label'))
    label_suffix = f'  {label}' if label else ''
    body = _formula_body(formula, display=True)
    if body:
        return f'{anchor}{body}{label_suffix}'
    # Last resort: a formula written as text with inline markup, no <tex-math>, <math> or <graphic> in it. It is
    # prose, not TeX, so it is not put between dollar signs.
    text = common.flat(' '.join(md for _, md in _render_content(formula, 2, skip=frozenset({'label'}))))
    return f'{anchor}{text}{label_suffix}' if text else ''


# ---------------------------------------------------------------------------
# Back matter
# ---------------------------------------------------------------------------


def render_floats_group(floats: ET.Element, level: int = 1) -> str:
    """Render a <floats-group> (figs/tables placed at article end); ``level`` is the document's heading level."""
    return '\n\n'.join(md for _, md in _render_content(floats, level))


def render_back(back: ET.Element, level: int = 2) -> str:
    """Render <back>, each of its sections headed at ``level``."""
    parts = []

    # JATS allows <back> to mix several block-level child types in any order:
    # <ack>, <app-group>/<app> (appendices — Nature places extended-data figs
    # here), bare <sec>s (extended methods), <ref-list>, <notes>, <fn-group>,
    # <bio>, <glossary>. Walk children once so order is preserved.
    for child in back:
        tag = common.get_tag(child)
        if tag == 'ack':
            # JATS convention: <ack> implies "Acknowledgments" even
            # without a <title>. Render the heading explicitly so it
            # doesn't disappear into the surrounding paragraph stream.
            sub_secs = child.findall('sec')
            only_secs = (
                all(common.get_tag(c) in ('sec', *_METADATA_TAGS) for c in child) and not (child.text or '').strip()
            )
            if sub_secs and only_secs:
                # If the inner <sec>s carry their own titles, let them
                # provide the heading. If not, prepend a default first.
                if not any(s.find('title') is not None for s in sub_secs):
                    parts.append(_heading(level, 'Acknowledgments'))
                for sec in sub_secs:
                    parts.append(render_sec(sec, level))
            else:
                # An <ack> with a title or paragraphs of its own renders whole, its <sec>s one level down.
                if child.find('title') is None:
                    parts.append(_heading(level, 'Acknowledgments'))
                parts.append(render_sec(child, level))
        elif tag == 'app-group':
            # A titled group heads its appendices one level down; an untitled
            # one is a bare container.
            if child.find('title') is not None or child.find('label') is not None:
                parts.append(render_sec(child, level))
            else:
                # Every child in order, an <app> headed at ``level``: the group may hold paragraphs beside them.
                parts.extend(md for _, md in _render_content(child, level - 1))
        elif tag in {'app', 'sec', 'bio'}:
            parts.append(render_sec(child, level))
        elif tag == 'ref-list':
            parts.append(render_ref_list(child, level))
        elif tag == 'notes':
            # <notes> typically holds Author contributions, Competing
            # interests, Data/Code availability, etc. Has a <title>
            # and one or more <p>/<sec> children — render as a section.
            parts.append(render_sec(child, level))
        elif tag == 'fn-group':
            parts.append(render_fn_group(child, level))
        elif tag == 'glossary':
            parts.append(render_glossary(child, level))

    return '\n\n'.join(part for part in parts if part)


def render_glossary(gloss: ET.Element, level: int = 2) -> str:
    """Render <glossary> headed at ``level``.

    Its <def-list>s, paragraphs and nested glossaries (headed one level down)
    follow in document order.
    """
    title_el = gloss.find('title')
    heading = inline_to_md(title_el).strip() if title_el is not None else 'Glossary'
    body = [md for _, md in _render_content(gloss, level, skip=frozenset({'label', 'title'}))]
    if not body:
        return ''
    return '\n\n'.join([_heading(level, heading), *body])


_FN_TYPE_LABELS = {
    'con': 'Author contributions',
    'COI-statement': 'Competing interests',
    'conflict': 'Conflict of interest',
    'financial-disclosure': 'Funding',
    'supported-by': 'Funding',
    'current-aff': 'Current address',
    'deceased': 'Deceased',
    'equal': 'Equal contribution',
    'presented-at': 'Presented at',
    'supplementary-material': 'Supplementary material',
    'other': 'Note',
}


# A footnote body's opening bold run, written as Markdown or, where markers would misparse, as HTML.
_LEAD_BOLD_RE = re.compile(r'\*\*(?P<md>.*?)\*\*|<strong>(?P<html>.*?)</strong>', re.DOTALL)


def render_fn_group(fn_group: ET.Element, level: int = 2) -> str:
    """Render <fn-group> with each <fn>'s typed entry as its own heading at ``level``.

    Footnotes carrying an fn-type whose label is well-known (Author
    contributions, Competing interests, Funding, ...) become standalone
    headed sections — one per fn — instead of being lumped under a
    single generic "Notes" heading.

    A fn-group's own <title> (if present) overrides any per-fn heading.
    Footnotes with no fn-type fall back to a shared "Notes" section.
    """
    explicit_title_el = fn_group.find('title')
    explicit_title = inline_to_md(explicit_title_el).strip() if explicit_title_el is not None else ''

    fns = fn_group.findall('fn')
    if not fns:
        return ''

    blocks: list[str] = []
    untyped_lines: list[str] = []

    for fn in fns:
        fn_type = fn.get('fn-type', '')
        label = common.flat_text(fn.find('label'))
        body = '\n\n'.join(md for _, md in _render_content(fn, level, skip=frozenset({'label'})))
        if not body:
            continue

        # JATS <fn> content model is just (p)+ — there's nowhere to
        # put a typed heading. PLOS Genetics works around this by
        # opening the first <p> with a bold heading
        # ("**Competing interests.** ..."). Detect that and promote
        # the inline heading to an H2 of its own.
        lead = _LEAD_BOLD_RE.match(body)
        if lead is not None:
            inline_heading = (lead['md'] if lead['md'] is not None else lead['html']).rstrip(':.').strip()
            after = body[lead.end() :].lstrip(' .').strip()
            if inline_heading and after:
                blocks.append(f'{_heading(level, inline_heading)}\n\n{after}')
                continue

        if explicit_title:
            untyped_lines.append(body)
        elif fn_type and fn_type in _FN_TYPE_LABELS:
            blocks.append(f'{_heading(level, _FN_TYPE_LABELS[fn_type])}\n\n{body}')
        elif label:
            untyped_lines.append(f'<sup>{label}</sup> {body}')
        else:
            untyped_lines.append(body)

    if untyped_lines:
        blocks.append(f'{_heading(level, explicit_title or "Notes")}\n\n' + '\n\n'.join(untyped_lines))

    return '\n\n'.join(blocks)


def _render_mixed_citation(ec: ET.Element) -> str:
    """Render a <mixed-citation> as a single inline string.

    JATS <mixed-citation> is a free-form text container with optional
    structured children (person-group, pub-id, etc.). Two
    pre-processing steps before falling back to inline_to_md:

    * Strip <pub-id> descendants. Their raw text values (DOIs, PMCIDs,
      PMIDs) would otherwise concatenate into a single unbroken digit
      run. They're re-emitted at the end as proper hyperlinks unless
      already present in the inline text.
    * Flatten <person-group>. inline_to_md walks
      <name>/<surname> + <given-names> as bare text with no spacing
      ("AdamZ.AdamskaI."), so the element is written as a
      pre-formatted "Surname Initials, ..." string.

    Both are replacements passed to inline_to_md; the tree is not changed,
    so a formula in the citation is written from the document's own element.
    """
    replace: dict[ET.Element, str] = {}
    for el in ec.iter():
        tag = common.get_tag(el)
        if tag == 'pub-id':
            replace[el] = ''
        elif tag == 'person-group':
            authors = []
            for sub in el:
                sub_tag = common.get_tag(sub)
                if sub_tag == 'name':
                    sn = common.flat(sub.findtext('surname'))
                    gn = common.flat(sub.findtext('given-names'))
                    authors.append(f'{sn} {gn}'.strip())
                elif sub_tag in {'string-name', 'collab'}:
                    authors.append(common.flat_text(sub))
                elif sub_tag == 'etal':
                    authors.append('et al.')
            replace[el] = ', '.join(a for a in authors if a)

    body = inline_to_md(ec, replace).strip()

    id_parts = []
    for pid in ec.findall('.//pub-id'):
        pid_type = pid.get('pub-id-type', '')
        val = common.flat(pid.text)
        if not val:
            continue
        if pid_type == 'doi' and val not in body:
            id_parts.append(f'[doi:{val}](https://doi.org/{val})')
        elif pid_type == 'pmid' and val not in body:
            id_parts.append(f'PMID:{val}')
        elif pid_type in ('pmcid', 'pmc') and val not in body:
            id_parts.append(f'PMC:{val}')
    if id_parts:
        body = (body + ' ' + ' '.join(id_parts)).strip()
    return body


_NUMBERED_REF_ID_RE = re.compile(r'B?(\d+)')


def render_ref_list(ref_list: ET.Element, level: int = 2) -> str:
    """Render <ref-list> headed at ``level``; the heading is "References" when it has no <title>."""
    title = inline_to_md(ref_list.find('title')).strip() or 'References'
    return '\n'.join([_heading(level, title), '', *_render_refs(ref_list)])


def _render_ref_list_in_sec(ref_list: ET.Element, level: int, sec_title: str) -> str:
    """Render a <ref-list> nested in a <sec> headed ``sec_title`` at ``level``.

    The section's heading already heads the list, so the list's own <title>
    adds a heading one level down only when it says something else — Bookshelf
    nests a "References" list under a "References" section. An untitled
    section emits no heading, so the list's heading takes ``level`` itself.
    """
    title = inline_to_md(ref_list.find('title')).strip()
    lines = _render_refs(ref_list)
    if not title or _heading_key(title) == _heading_key(sec_title):
        return '\n'.join(lines)
    return '\n'.join([_heading(level + 1 if sec_title else level, title), '', *lines])


def _heading_key(text: str) -> str:
    """Heading text reduced for equality: case-folded, trailing ``.`` and ``:`` dropped."""
    return text.rstrip('.:').casefold()


def _ref_label(ref: ET.Element) -> str:
    """The <ref>'s <label>, else the number a PMC-style ``B12`` or ``12`` id carries; ``''`` otherwise."""
    label = common.flat_text(ref.find('label'))
    if label:
        return label
    match = _NUMBERED_REF_ID_RE.fullmatch(ref.get('id', ''))
    return match.group(1) if match else ''


def _render_refs(ref_list: ET.Element) -> list[str]:  # noqa: C901, PLR0912, PLR0915
    """Render each <ref> as its anchor line and its citation line, entries blank-line separated.

    The citation line opens with the reference's label when it has one; a
    citation whose <ref> carries only an opaque id (``CR45``, ``bib7``,
    ``brca1.REF.doe.2020``) stands unlabelled behind its anchor.
    """
    lines: list[str] = []

    for ref in ref_list.findall('ref'):
        ref_id = ref.get('id', '')
        # Nature et al. wrap the citation in <citation-alternatives>; older
        # NLM dialects use a bare <citation>. Search descendants and accept
        # any of the three flavours. Use `is not None` checks rather than
        # `or` chains: an Element with no subelements is falsy in boolean
        # context (deprecated since Python 3.12), so a leaf <mixed-citation>
        # carrying only text would be skipped.
        ec = ref.find('.//element-citation')
        is_mixed = False
        if ec is None:
            ec = ref.find('.//mixed-citation')
            is_mixed = ec is not None
        if ec is None:
            ec = ref.find('.//citation')
        if ec is None:
            continue

        label = _ref_label(ref)
        # A label such as "11." already carries its period.
        prefix = f'{label}{"" if label.endswith(".") else "."} ' if label else ''

        # Mixed-citation is a free-form text container — render verbatim
        # via inline_to_md. Trying to extract structured fields from it
        # tends to lose the citation prose, since most of the content is
        # bare text rather than child elements.
        if is_mixed:
            body = _render_mixed_citation(ec)
            if lines:
                lines.append('')
            lines.append(f'<a id="{ref_id}"></a>')
            lines.append(f'{prefix}{body}'.rstrip())
            continue

        # Authors
        pg = ec.find('person-group')
        authors = []
        if pg is not None:
            for name in pg.findall('name'):
                sn = common.flat(name.findtext('surname'))
                gn = common.flat(name.findtext('given-names'))
                authors.append(f'{sn} {gn}'.strip())
            for sname in pg.findall('string-name'):
                # Nature uses <string-name> instead of <name> for free-form
                # author strings.
                authors.append(common.flat_text(sname))
            for collab in pg.findall('collab'):
                authors.append(common.flat_text(collab))
            if pg.find('etal') is not None:
                authors.append('et al.')
        authors_str = ', '.join(a for a in authors if a)

        # Title
        title_elem = ec.find('article-title')
        art_title = inline_to_md(title_elem).strip() if title_elem is not None else ''

        source = common.flat(ec.findtext('source'))  # journal / book

        # Numeric fields
        year = common.flat(ec.findtext('year'))
        volume = common.flat(ec.findtext('volume'))
        issue = common.flat(ec.findtext('issue'))
        fpage = common.flat(ec.findtext('fpage'))
        lpage = common.flat(ec.findtext('lpage'))
        pages = f'{fpage}–{lpage}' if fpage and lpage else fpage
        publisher_loc = common.flat(ec.findtext('publisher-loc'))
        publisher_name = common.flat(ec.findtext('publisher-name'))

        # Build citation string
        seg = []
        if authors_str:
            authors_suffix = '' if authors_str.rstrip().endswith('.') else '.'
            seg.append(authors_str + authors_suffix)
        if art_title:
            # Avoid double period when title already ends with punctuation.
            suffix = '' if art_title.rstrip().endswith(('.', '?', '!')) else '.'
            seg.append(art_title + suffix)
        if source:
            journal_part = f'*{source}*'
            if year:
                journal_part += f' {year}'
            if volume:
                journal_part += f';**{volume}**'
                if issue:
                    journal_part += f'({issue})'
            if pages:
                journal_part += f':{pages}'
            seg.append(journal_part + '.')
        # Book / proceedings refs: render publisher location and name as
        # "Loc: Publisher." (e.g. "Princeton: Princeton University Press.")
        if publisher_loc or publisher_name:
            pub = ': '.join(p for p in (publisher_loc, publisher_name) if p)
            seg.append(pub + '.')

        # Pub IDs
        id_parts = []
        for pid in ec.findall('pub-id'):
            pid_type = pid.get('pub-id-type', '')
            val = common.flat(pid.text)
            if not val:
                continue
            if pid_type == 'doi':
                id_parts.append(f'[doi:{val}](https://doi.org/{val})')
            elif pid_type == 'pmid':
                id_parts.append(f'PMID:{val}')
            elif pid_type in ('pmcid', 'pmc'):
                id_parts.append(f'PMC:{val}')
        if id_parts:
            seg.append(' '.join(id_parts))

        body = ' '.join(seg).strip()
        # Element-citation with no structured content at all — render
        # the element's text as a last resort rather than emitting just
        # an empty label line.
        if not body:
            body = inline_to_md(ec).strip()

        if lines:
            lines.append('')
        lines.append(f'<a id="{ref_id}"></a>')
        lines.append(f'{prefix}{body}'.rstrip())

    return lines


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

# A sign alone in a superscript, straight before one that opens with a digit: one exponent split in two.
_SPLIT_EXPONENT_RE = re.compile(r'<sup>([-+\u2212\u2013])</sup><sup>(?=\d)')
_WRAPPER_META_TAGS = frozenset({'processing-meta', 'collection-meta', 'book-meta'})


def render(root: ET.Element) -> str:
    """Render a parsed JATS ``<article>`` root to Markdown.

    The dispatcher in :func:`litdown.convert` parses and sniffs the root,
    then calls this; it does not re-parse.
    """
    front = root.find('front')
    body = root.find('body')
    back = root.find('back')
    # <floats-group> (Archiving only) holds the figs/tables a publisher
    # places at article end rather than inline.
    floats = root.find('floats-group')
    return _render_document(
        [
            render_front(front) if front is not None else '',
            render_body(body) if body is not None else '',
            render_back(back) if back is not None else '',
            render_floats_group(floats) if floats is not None else '',
            *_sub_article_sections(root),
        ]
    )


def _sub_article_sections(parent: ET.Element) -> list[str]:
    """Render each <sub-article> and <response> under ``parent`` as a section of the document, nested ones after.

    A sub-article is an article within the article: a decision letter, the authors' reply, or the whole text in
    another language. One with a <front> renders it as the article's is; one with a <front-stub> is headed by its
    title, or by its ``article-type`` where it has none.
    """
    sections = []
    for sub in parent:
        if common.get_tag(sub) not in ('sub-article', 'response'):
            continue
        front, stub = sub.find('front'), sub.find('front-stub')
        if front is not None:
            head = render_front(front)
        else:
            title_group = stub.find('title-group') if stub is not None else None
            title = _title_group_heading(title_group, 'article-title') if title_group is not None else ''
            kind = sub.get('article-type') or sub.get('response-type') or common.get_tag(sub)
            head = _heading(1, title or kind.replace('-', ' ').capitalize())
        body, back, floats = sub.find('body'), sub.find('back'), sub.find('floats-group')
        parts = [
            head,
            render_body(body) if body is not None else '',
            render_back(back) if back is not None else '',
            render_floats_group(floats) if floats is not None else '',
        ]
        sections.append('\n\n'.join(part for part in parts if part))
        sections.extend(_sub_article_sections(sub))
    return sections


def render_book_part_wrapper(root: ET.Element) -> str:
    """Render a parsed BITS ``<book-part-wrapper>`` root to Markdown.

    The wrapper holds one unit of a book; Europe PMC serves NCBI Bookshelf
    content as a wrapper around one ``<book-part>`` — a chapter. The part's
    ``<book-part-meta>`` takes the place of an article's ``<front>``; its
    ``<body>`` and ``<back>`` share the article content model and render
    the same way.

    Raises:
        ValueError: If the wrapper does not hold exactly one unit, or that
            unit is not a ``<book-part>`` — a ``<book-app>``, ``<preface>``,
            ``<glossary>``, ``<ref-list>``, ...
    """
    units = [child for child in root if common.get_tag(child) not in _WRAPPER_META_TAGS]
    if len(units) != 1 or common.get_tag(units[0]) != 'book-part':
        held = ' '.join(f'<{common.get_tag(unit)}>' for unit in units) or 'no unit'
        raise ValueError(f'book-part-wrapper holds {held}; only one <book-part> is rendered')
    return _render_document(_book_part_sections(units[0], level=1))


def render_book_part(part: ET.Element, level: int) -> str:
    """Render a ``<book-part>`` nested in a ``<body>``, its title headed at ``level``.

    BITS lets a part's body end in further parts — a Bookshelf part whose
    chapters nest. Meta, body and back render as they do at the top level,
    one heading level down per nesting, without rules between them.
    """
    return '\n\n'.join(_book_part_sections(part, level))


def _book_part_sections(part: ET.Element, level: int) -> list[str]:
    """Render a <book-part>'s meta, body and back, the title headed at ``level``; absent or empty ones are omitted."""
    meta = part.find('book-part-meta')
    body = part.find('body')
    back = part.find('back')
    sections = [
        render_book_part_meta(meta, level) if meta is not None else '',
        render_body(body, level + 1) if body is not None else '',
        render_back(back, level + 1) if back is not None else '',
    ]
    return [section for section in sections if section]


def render_book_part_meta(meta: ET.Element, level: int = 1) -> str:
    """Render ``<book-part-meta>`` as front matter: the labelled title headed at ``level``, then each abstract."""
    parts: list[str] = []
    title_group = meta.find('title-group')
    heading = _title_group_heading(title_group, 'title') if title_group is not None else ''
    if heading:
        parts.append(_heading(level, heading))
    parts.extend(render_abstract(abstract, level + 1) for abstract in meta.findall('abstract'))
    return '\n\n'.join(parts)


def _render_document(sections: list[str]) -> str:
    """Join a document's top-level sections with horizontal rules and fuse split superscripts.

    Empty sections are dropped, so a front matter or back that rendered
    nothing leaves no stray rule.

    SPEC DEVIATION (post-process): some publisher source splits a numeric
    exponent across two adjacent ``<sup>`` tags (``10<sup>-</sup><sup>4</sup>``).
    Any consumer would show that as "-4" anyway, so the pair is collapsed.
    Only that shape, a lone sign and then a digit: any other adjacent pair is
    two superscripts (a unit exponent and a footnote marker, an allele name
    and its suffix), and fusing those corrupts both.
    """
    md = '\n\n---\n\n'.join(section for section in sections if section)
    return _SPLIT_EXPONENT_RE.sub(r'<sup>\1', md)


# ---------------------------------------------------------------------------
# Block dispatch
# ---------------------------------------------------------------------------

# Block-level tag → renderer taking the element and the enclosing section's
# heading level; the table :func:`_render_content` walks children against.
# <p> is handled by the walker itself (it yields several fragments). A tag
# absent here is inline content to the walker.
_BLOCK_RENDERERS: dict[str, Callable[[ET.Element, int], str]] = {
    'sec': lambda el, level: render_sec(el, level + 1),
    'app': lambda el, level: render_sec(el, level + 1),
    'ack': lambda el, level: render_sec(el, level + 1),
    'bio': lambda el, level: render_sec(el, level + 1),
    'notes': lambda el, level: render_sec(el, level + 1),
    'list': render_list,
    'def-list': render_def_list,
    'fig': lambda el, _level: render_fig(el),
    'fig-group': _render_group,
    'table-wrap': render_table_wrap,
    'table-wrap-group': _render_group,
    'array': render_table,
    'table': render_table,
    'disp-formula': lambda el, _level: render_formula(el),
    'disp-formula-group': _render_group,
    'boxed-text': render_boxed_text,
    'disp-quote': render_disp_quote,
    'code': lambda el, _level: render_code_block(el),
    'preformat': lambda el, _level: render_code_block(el),
    'statement': render_statement,
    'supplementary-material': render_supplementary,
    'graphic': _render_graphic,
    'media': _render_graphic,
    'ref-list': lambda el, level: render_ref_list(el, level + 1),
    'fn-group': lambda el, level: render_fn_group(el, level + 1),
    'glossary': lambda el, level: render_glossary(el, level + 1),
    'book-part': lambda el, level: render_book_part(el, level + 1),
}
