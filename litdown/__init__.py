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
    return _render(source)[0]


def formula_statuses(source: str | pathlib.Path | bytes | IO[bytes]) -> list[FormulaStatus]:
    """List each formula the Markdown of :func:`convert` writes as LaTeX, in the order it writes them, with its status.

    ``source`` is what :func:`convert` takes; the formulas come from the same
    rendering. A formula is failed when its LaTeX holds a character the
    converter has no LaTeX mapping for, kept as printed, so it cannot say the
    formula compiles; every other formula is ok. Each has its index in the
    list, its id attribute where the XML has one, and the LaTeX written. No
    model, no LaTeX run: the result depends only on ``source``.

    Raises:
        ValueError: On a root :func:`convert` rejects.
    """
    return _render(source)[1]


def _render(source: str | pathlib.Path | bytes | IO[bytes]) -> tuple[str, list[FormulaStatus]]:
    root = _parse_root(source)
    if root is None:
        return '', []
    name = common.get_tag(root)
    if name == 'article':
        return mathml.record_formulas(lambda: jats.render(root))
    if name == 'book-part-wrapper':
        return mathml.record_formulas(lambda: jats.render_book_part_wrapper(root))
    if name == 'full-text-retrieval-response':
        return mathml.record_formulas(lambda: elsevier.render(root))
    raise ValueError(f'unrecognized root element: {root.tag}')


def _parse_root(source: str | pathlib.Path | bytes | IO[bytes]) -> ET.Element | None:
    parseable = io.BytesIO(source) if isinstance(source, bytes) else source
    return defusedxml.ElementTree.parse(parseable).getroot()
