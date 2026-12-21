"""`formula_statuses` reports each formula element `convert` renders, failed when it holds a kept character."""

from pathlib import Path

import defusedxml.ElementTree
import pytest

import litdown
from litdown import FormulaStatus, TokenChar, convert, formula_statuses, mathml

_FIXTURES_DIR = Path(__file__).parent / 'fixtures'
# The committed Elsevier documents, and the latest version of each PMC article fetched into its own directory.
_FIXTURE_DOCUMENTS = sorted((_FIXTURES_DIR / 'elsevier').glob('*.xml')) + [
    versions[-1] for d in sorted(_FIXTURES_DIR.glob('PMC*')) if (versions := sorted(d.glob(f'{d.name}.*.xml')))
]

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


_NS_OPEN = b'<article xmlns:mml="http://www.w3.org/1998/Math/MathML" xmlns:xlink="http://www.w3.org/1999/xlink"><body>'
_X = b'<inline-formula><mml:math><mml:mi>x</mml:mi></mml:math></inline-formula>'
_CAPTION_LETTERS = 'w' * 112
# The alt text is cut at 120 characters, inside the caption's formula.
_GRAPHIC_TABLE_WITH_A_FORMULA_IN_ITS_CAPTION = (
    _NS_OPEN
    + b'<table-wrap id="t1"><label>T1</label><caption><p>'
    + _CAPTION_LETTERS.encode()
    + b'<inline-formula><mml:math><mml:mi>x</mml:mi><mml:mo>+</mml:mo><mml:mi>y</mml:mi></mml:math></inline-formula>'
    + b'</p></caption><graphic xlink:href="a.png"/></table-wrap>'
    + _CLOSE
)
_SEC_AND_REF_LIST_TITLED_ALIKE = (
    _NS_OPEN
    + b'<sec><title>Refs '
    + _X
    + b'</title><ref-list><title>Refs '
    + _X
    + b'</title><ref id="r1"><mixed-citation>A.</mixed-citation></ref></ref-list></sec>'
    + _CLOSE
)
_TWO_HEADER_ROWS_ALIKE = (
    _NS_OPEN
    + b'<table-wrap id="t1"><table><thead><tr><th>'
    + _X
    + b'</th></tr><tr><th>'
    + _X
    + b'</th></tr></thead><tbody><tr><td>1</td></tr></tbody></table></table-wrap>'
    + _CLOSE
)


def test_alt_text_cut_inside_a_formula_is_written_as_before() -> None:
    assert convert(_GRAPHIC_TABLE_WITH_A_FORMULA_IN_ITS_CAPTION) == (
        f'<a id="t1"></a>\n\n**T1** {_CAPTION_LETTERS}$x+y$\n\n![T1: {_CAPTION_LETTERS}$x+y](a.png)'
    )


def test_caption_formula_cut_short_in_alt_text_has_one_status() -> None:
    assert formula_statuses(_GRAPHIC_TABLE_WITH_A_FORMULA_IN_ITS_CAPTION) == [
        FormulaStatus(0, None, 'mathml', 'x+y', ())
    ]


def test_document_carrying_noncharacters_converts() -> None:
    doc = (
        _OPEN
        + '<p>a ﷐ b <inline-formula><mml:math><mml:mtext>a﷑</mml:mtext></mml:math></inline-formula></p>'.encode()
        + _CLOSE
    )
    assert convert(doc) == 'a ﷐ b $\\text{a﷑}$'


def test_ref_list_titled_as_its_section_writes_one_heading() -> None:
    assert convert(_SEC_AND_REF_LIST_TITLED_ALIKE) == '## Refs $x$\n\n<a id="r1"></a>\nA.'


def test_header_rows_holding_the_same_formula_are_merged_into_one() -> None:
    assert convert(_TWO_HEADER_ROWS_ALIKE) == '<a id="t1"></a>\n\n**** \n\n| $x$ |\n| --- |\n| 1 |'


def test_two_header_rows_report_each_formula_element_its_own_status() -> None:
    doc = (
        _NS_OPEN
        + b'<table-wrap id="t1"><table><thead><tr><th>A</th><th><inline-formula id="h1">'
        + _MULTIMAP
        + b'</inline-formula></th></tr><tr><th><inline-formula id="h2"><tex-math>\\text{'
        + '⊸'.encode()
        + b'}</tex-math></inline-formula></th><th>B</th></tr></thead>'
        + b'<tbody><tr><td>1</td><td>2</td></tr></tbody></table></table-wrap>'
        + _CLOSE
    )
    assert formula_statuses(doc) == [
        FormulaStatus(0, 'h1', 'mathml', r'\text{⊸}', (TokenChar('⊸', 'math/mi[1]'),)),
        FormulaStatus(1, 'h2', 'tex-math', r'\text{⊸}', ()),
    ]


def test_formula_in_a_rowspan_cell_has_one_status() -> None:
    doc = (
        _NS_OPEN
        + b'<table-wrap id="t1"><table><tbody><tr><td rowspan="2"><inline-formula id="i1">'
        + _X_AT_MOST_2
        + b'</inline-formula></td><td>a</td></tr><tr><td>b</td></tr></tbody></table></table-wrap>'
        + _CLOSE
    )
    assert formula_statuses(doc) == [FormulaStatus(0, 'i1', 'mathml', r'x\leq2', ())]


def test_formula_element_rendered_twice_has_one_status() -> None:
    root = defusedxml.ElementTree.fromstring(_OPEN + b'<p>' + _X_AT_MOST_2 + b'</p>' + _CLOSE)
    [math] = root.iter('{http://www.w3.org/1998/Math/MathML}math')

    def render_twice(_: object) -> str:
        return mathml.write_mathml(math, 'i1', display=False) + mathml.write_mathml(math, 'i1', display=False)

    assert mathml.record_formulas(root, render_twice)[1] == {math: FormulaStatus(0, 'i1', 'mathml', r'x\leq2', ())}


def test_formula_in_a_citation_has_a_status() -> None:
    doc = (
        _NS_OPEN
        + b'</body><back><ref-list><ref id="r1"><mixed-citation><person-group><name><surname>Doe</surname>'
        + b'<given-names>J</given-names></name></person-group>. On <inline-formula id="c1">'
        + _X_AT_MOST_2
        + b'</inline-formula> maps. <pub-id pub-id-type="doi">10.1/x</pub-id></mixed-citation></ref></ref-list>'
        + b'</back></article>'
    )
    assert formula_statuses(doc) == [FormulaStatus(0, 'c1', 'mathml', r'x\leq2', ())]


def test_statuses_are_in_document_order() -> None:
    doc = (
        b'<full-text-retrieval-response xmlns:mml="http://www.w3.org/1998/Math/MathML"><originalText><article>'
        b'<floats><table id="tb1"><label>Table 1</label><caption><simple-para>Rates <inline-formula id="fo2">'
        + _X_AT_MOST_2
        + b'</inline-formula></simple-para></caption></table></floats><body><sections><section>'
        b'<section-title>S</section-title><para>Let <inline-formula id="fo1">'
        + _MULTIMAP
        + b'</inline-formula> <float-anchor refid="tb1"/>.</para></section></sections></body>'
        b'</article></originalText></full-text-retrieval-response>'
    )
    assert [(s.index, s.id) for s in formula_statuses(doc)] == [(0, 'fo2'), (1, 'fo1')]


def test_status_of_an_inline_formula_is_its_latex_on_one_line_as_written() -> None:
    doc = (
        _OPEN
        + b'<p>So <inline-formula id="i1"><mml:math><mml:mtable>'
        + b'<mml:mtr><mml:mtd><mml:mi>a</mml:mi></mml:mtd></mml:mtr>'
        + b'<mml:mtr><mml:mtd><mml:mi>b</mml:mi></mml:mtd></mml:mtr>'
        + b'</mml:mtable></mml:math></inline-formula>.</p>'
        + _CLOSE
    )
    assert formula_statuses(doc) == [FormulaStatus(0, 'i1', 'mathml', r'\begin{array}{c} a \\ b \end{array}', ())]


def test_status_of_an_inline_author_tex_formula_is_its_tex_on_one_line_as_written() -> None:
    doc = _OPEN + b'<p>So <inline-formula id="i1"><tex-math>a\n+b</tex-math></inline-formula>.</p>' + _CLOSE
    assert formula_statuses(doc) == [FormulaStatus(0, 'i1', 'tex-math', 'a +b', ())]


def _in_a_cell(content: bytes) -> bytes:
    return (
        _OPEN
        + b'<table-wrap id="t1"><table><tbody><tr><td>'
        + content
        + b'</td></tr></tbody></table></table-wrap>'
        + _CLOSE
    )


def test_bars_of_a_table_cell_formula_take_the_table_escape() -> None:
    doc = _in_a_cell(
        b'<inline-formula><mml:math><mml:mo>|</mml:mo><mml:mi>x</mml:mi><mml:mo>|</mml:mo></mml:math></inline-formula>'
    )
    assert convert(doc) == '<a id="t1"></a>\n\n**** \n\n|  |\n| --- |\n| $\\|x\\|$ |'


def test_bar_in_table_cell_text_is_escaped() -> None:
    assert convert(_in_a_cell(b'a|b')).endswith('| a\\|b |')


def test_tex_math_opened_by_template_braces_is_written_as_its_formula() -> None:
    tex = b'\\documentclass[12pt]{minimal}\\begin{document}\n}{}$x^2$\\end{document}'
    doc = _OPEN + b'<p>So <inline-formula><tex-math>' + tex + b'</tex-math></inline-formula>.</p>' + _CLOSE
    assert convert(doc) == 'So $x^2$.'


def test_fixture_documents_are_found() -> None:
    assert _FIXTURE_DOCUMENTS


@pytest.mark.parametrize('xml_path', _FIXTURE_DOCUMENTS, ids=lambda p: p.name)
def test_markdown_is_the_same_while_formulas_are_recorded(xml_path: Path) -> None:
    root = defusedxml.ElementTree.fromstring(xml_path.read_bytes())
    assert mathml.record_formulas(root, litdown._render)[0] == convert(xml_path)


@pytest.mark.parametrize('xml_path', _FIXTURE_DOCUMENTS, ids=lambda p: p.name)
def test_statuses_are_of_distinct_elements_of_the_document_in_its_order(xml_path: Path) -> None:
    root = defusedxml.ElementTree.fromstring(xml_path.read_bytes())
    position = {element: i for i, element in enumerate(root.iter())}
    statuses = mathml.record_formulas(root, litdown._render)[1]
    places = [position[element] for element in statuses]
    assert (places, [s.index for s in statuses.values()]) == (sorted(set(places)), list(range(len(statuses))))
