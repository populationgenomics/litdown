"""`formula_statuses` reports each formula a document's Markdown writes, failed when it holds a kept character."""

import re
from pathlib import Path

import pytest

from litdown import FormulaStatus, TokenChar, convert, formula_statuses

_FIXTURES_DIR = Path(__file__).parent / 'fixtures'
_FIXTURE_DOCUMENTS = sorted(_FIXTURES_DIR.glob('PMC*/PMC*.*.xml')) + sorted((_FIXTURES_DIR / 'elsevier').glob('*.xml'))

_OPEN = b'<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><body>'
_CLOSE = b'</body></article>'
_REGISTERED_OVER_P = (
    b'<mml:math><mml:mover accent="true"><mml:mi>p</mml:mi><mml:mo>&#xAE;</mml:mo></mml:mover></mml:math>'
)
_X_AT_MOST_2 = b'<mml:math><mml:mi>x</mml:mi><mml:mo>&#x2264;</mml:mo><mml:mn>2</mml:mn></mml:math>'
_MULTIMAP = b'<mml:math><mml:mi>&#x22B8;</mml:mi></mml:math>'
_TWO_FORMULAS = (
    _OPEN
    + b'<p>Let <inline-formula id="i1">'
    + _X_AT_MOST_2
    + b'</inline-formula>.</p><disp-formula id="e1">'
    + _REGISTERED_OVER_P
    + b'</disp-formula>'
    + _CLOSE
)


def test_formula_with_a_kept_character_is_failed_with_the_character_and_its_place() -> None:
    doc = _OPEN + b'<disp-formula id="e1">' + _REGISTERED_OVER_P + b'</disp-formula>' + _CLOSE
    [status] = formula_statuses(doc)
    assert (status.status, status.kept_as_printed) == ('failed', (TokenChar('®', 'math/mover[1]/mo[2]'),))


def test_fully_mapped_formula_is_ok() -> None:
    doc = _OPEN + b'<disp-formula id="e1">' + _X_AT_MOST_2 + b'</disp-formula>' + _CLOSE
    assert formula_statuses(doc) == [FormulaStatus(0, 'e1', 'mathml', r'x\leq2', ())]


def test_formula_written_from_author_tex_is_ok_though_its_mathml_holds_a_kept_character() -> None:
    doc = (
        _OPEN
        + b'<disp-formula id="e1"><alternatives><tex-math>\\textregistered p</tex-math>'
        + _REGISTERED_OVER_P
        + b'</alternatives></disp-formula>'
        + _CLOSE
    )
    assert formula_statuses(doc) == [FormulaStatus(0, 'e1', 'tex-math', r'\textregistered p', ())]


def test_document_lists_each_formula_in_order_with_its_status() -> None:
    statuses = formula_statuses(_TWO_FORMULAS)
    assert [(s.index, s.id, s.latex, s.status) for s in statuses] == [
        (0, 'i1', r'x\leq2', 'ok'),
        (1, 'e1', r'\overset{\text{®}}{p}', 'failed'),
    ]


def test_markdown_writes_a_failed_formula_as_printed_with_no_marker() -> None:
    assert convert(_TWO_FORMULAS) == 'Let $x\\leq2$.\n\n<a id="e1"></a>\n$$\n\\overset{\\text{®}}{p}\n$$'


def test_formula_in_a_table_cell_has_a_status() -> None:
    doc = (
        _OPEN
        + b'<table-wrap id="t1"><table><tbody><tr><td><inline-formula id="i1">'
        + _MULTIMAP
        + b'</inline-formula></td></tr></tbody></table></table-wrap>'
        + _CLOSE
    )
    assert formula_statuses(doc) == [FormulaStatus(0, 'i1', 'mathml', r'\text{⊸}', (TokenChar('⊸', 'math/mi[1]'),))]


def test_formula_in_the_article_title_has_a_status() -> None:
    doc = (
        b'<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><front><article-meta><title-group>'
        b'<article-title>On <inline-formula id="i0">'
        + _MULTIMAP
        + b'</inline-formula> maps</article-title></title-group></article-meta></front><body><p>x</p></body></article>'
    )
    assert formula_statuses(doc) == [FormulaStatus(0, 'i0', 'mathml', r'\text{⊸}', (TokenChar('⊸', 'math/mi[1]'),))]


def test_formula_the_markdown_does_not_write_has_no_status() -> None:
    doc = (
        b'<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><front><article-meta><kwd-group><kwd>'
        b'<inline-formula>'
        + _MULTIMAP
        + b'</inline-formula></kwd></kwd-group></article-meta></front><body><p>x</p></body></article>'
    )
    assert formula_statuses(doc) == []


def test_elsevier_document_lists_its_inline_and_display_formulas_in_order() -> None:
    doc = (
        b'<full-text-retrieval-response xmlns:mml="http://www.w3.org/1998/Math/MathML"><originalText><article>'
        b'<body><sections><section><section-title>S</section-title><para>Let <inline-formula id="fo1">'
        + _X_AT_MOST_2
        + b'</inline-formula>.</para><formula id="fo2">'
        + _MULTIMAP
        + b'</formula></section></sections></body></article></originalText></full-text-retrieval-response>'
    )
    assert formula_statuses(doc) == [
        FormulaStatus(0, 'fo1', 'mathml', r'x\leq2', ()),
        FormulaStatus(1, 'fo2', 'mathml', r'\text{⊸}', (TokenChar('⊸', 'math/mi[1]'),)),
    ]


@pytest.mark.parametrize('xml_path', _FIXTURE_DOCUMENTS, ids=lambda p: p.name)
def test_statuses_are_the_formulas_the_markdown_writes_in_order(xml_path: Path) -> None:
    md = convert(xml_path)
    outside: list[str] = []
    pos = 0
    for status in formula_statuses(xml_path):
        latex = re.escape(status.latex)
        written = re.compile(rf'\$\$\n?{latex}\n?\$\$|\${latex}\$')
        found = written.search(md, pos)
        assert found is not None, f'formula {status.index} {status.latex!r} is not written after offset {pos}'
        outside.append(md[pos : found.start()])
        pos = found.end()
    outside.append(md[pos:])
    # A `$` outside the statuses' formulas opens a formula with no status; one before a digit is a price in the prose.
    assert [text for text in outside if re.search(r'(?<!\\)\$(?!\d)', text)] == []
