"""litdown — convert scholarly full-text XML to Markdown.

Ships two dialects behind a single :func:`convert` entry point, which
sniffs the document root and dispatches:

* **JATS** — a journal ``<article>`` (PMC / NLM full text) or a BITS
  ``<book-part-wrapper>`` (one NCBI Bookshelf chapter, as Europe PMC serves
  it), via :mod:`litdown.jats`.
* **Elsevier** (``<full-text-retrieval-response>``) — the ScienceDirect
  Article Retrieval API's ``xocs``/``ja``/``ce`` schema, via
  :mod:`litdown.elsevier`.

The :mod:`litdown.mathml` MathML→LaTeX converter and the dialect-neutral
leaves in :mod:`litdown.common` are shared across both dialects.
"""

from __future__ import annotations

import importlib.metadata
import io
import pathlib
import xml.etree.ElementTree as ET
from typing import IO

import defusedxml.ElementTree

from litdown import common, elsevier, jats, mathml

# Re-exported as the package's public API (see __all__): callers use
# `from litdown import mml_to_tex, render_mathml`.
from litdown.mathml import FormulaStatus, TokenChar, kept_as_printed, mml_to_tex, render_mathml, unaccounted_tokens

try:
    __version__ = importlib.metadata.version('litdown')
except importlib.metadata.PackageNotFoundError:
    # Package metadata not available — e.g. running directly from the
    # source tree without an editable install.
    __version__ = '0.0.0+unknown'

__all__ = [
    'FormulaStatus',
    'TokenChar',
    '__version__',
    'convert',
    'formula_statuses',
    'kept_as_printed',
    'mml_to_tex',
    'render_mathml',
    'unaccounted_tokens',
]


def convert(source: str | pathlib.Path | bytes | IO[bytes]) -> str:
    """Convert scholarly full-text XML to Markdown.

    ``source`` is a filesystem path (``str`` / ``pathlib.Path``), the XML
    ``bytes`` already in hand, or an open binary stream — a caller that has
    fetched the document need not spill it to a temp file first.

    Sniffs the root element's local name (a single cheap parse) and
    dispatches to the matching dialect. An unrecognised root raises
    rather than returning ``''`` — a silent empty string would mask
    "wrong bytes" bugs in the caller, the exact failure mode the Elsevier
    dialect was added to fix.
    """
    root = _parse_root(source)
    if root is None:
        return ''
    return _render(root)


def formula_statuses(source: str | pathlib.Path | bytes | IO[bytes]) -> list[FormulaStatus]:
    """List the status of each formula element :func:`convert` renders, in document order.

    ``source`` is what :func:`convert` takes. A status is ``failed`` when its
    LaTeX holds a character the converter has no LaTeX mapping for, kept as
    printed, so it cannot say the formula compiles; every other is ``ok``.
    Each formula element a formula writer renders while :func:`convert` runs
    has one status, however often it is rendered, at its position in the
    source tree (:func:`litdown.mathml.record_formulas`). Every formula the
    Markdown writes has a status, since a formula is written only by its
    writer. A formula rendered and then cut or dropped (a caption cut to its
    alt text) has one too, so the list may hold a formula the Markdown does
    not show in full, and never misses one it shows. No model, no LaTeX run:
    the result depends only on ``source``.

    Raises:
        ValueError: On a root :func:`convert` rejects.
    """
    root = _parse_root(source)
    if root is None:
        return []
    return list(mathml.record_formulas(root, _render)[1].values())


def _render(root: ET.Element) -> str:
    """The Markdown of a parsed document, by the dialect its root names."""
    name = common.get_tag(root)
    if name == 'article':
        markdown = jats.render(root)
    elif name == 'book-part-wrapper':
        markdown = jats.render_book_part_wrapper(root)
    elif name == 'full-text-retrieval-response':
        markdown = elsevier.render(root)
    else:
        raise ValueError(f'unrecognized root element: {root.tag}')
    return common.check_no_emphasis_sentinel(markdown)


def _parse_root(source: str | pathlib.Path | bytes | IO[bytes]) -> ET.Element | None:
    parseable = io.BytesIO(source) if isinstance(source, bytes) else source
    return defusedxml.ElementTree.parse(parseable).getroot()
