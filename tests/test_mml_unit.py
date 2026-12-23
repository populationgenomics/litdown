"""Comprehensive unittest suite for litdown.mathml.

Structure:
  - Tier 1  HandWritten*  — per-element white-box tests
  - Tier 2  Regression*   — data-driven tests over the curated W3C subset
                           in tests/w3c_mml/ (locked in by tests/golden.json)
  - Tier 3  Compile*      — smoke-compile every Tier-1 expression with pdflatex
                           (skipped when pdflatex is not on PATH)

Run with:
    python3 -m pytest tests/test_mml_unit.py -v
or:
    python3 -m unittest tests.test_mml_unit
"""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path

from defusedxml.ElementTree import fromstring as defused_fromstring

from litdown.mathml import TokenChar, kept_as_printed, mml_to_tex, render_mathml, unaccounted_tokens

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

MML_NS = 'http://www.w3.org/1998/Math/MathML'


def parse(mml: str) -> ET.Element:
    """Parse a MathML snippet, wrapping bare fragments in <math> if needed."""
    if not mml.strip().startswith('<math'):
        mml = f'<math xmlns="{MML_NS}">{mml}</math>'
    return defused_fromstring(mml)


def tex(mml: str) -> str:
    """Parse MML snippet and return its LaTeX string."""
    return mml_to_tex(parse(mml)).strip()


def normalise(s: str) -> str:
    """Strip all whitespace for structural comparison."""
    return re.sub(r'\s+', '', s)


# ---------------------------------------------------------------------------
# Tier 1: Hand-written unit tests
# ---------------------------------------------------------------------------


class HandWrittenTokens(unittest.TestCase):
    """Token elements: mi, mn, mo, mtext, mspace, ms."""

    # --- mi ---

    def test_mi_single_letter(self):
        self.assertEqual(tex('<mi>x</mi>'), 'x')

    def test_mi_greek(self):
        self.assertEqual(tex('<mi>α</mi>'), r'\alpha')

    def test_mi_known_function(self):
        self.assertEqual(tex('<mi>sin</mi>'), r'\sin')
        self.assertEqual(tex('<mi>ln</mi>'), r'\ln')
        self.assertEqual(tex('<mi>arctan</mi>'), r'\arctan')

    def test_mi_mathvariant_normal(self):
        self.assertEqual(tex('<mi mathvariant="normal">A</mi>'), r'\mathrm{A}')

    def test_mi_mathvariant_bold(self):
        self.assertEqual(tex('<mi mathvariant="bold">x</mi>'), r'\mathbf{x}')

    def test_mi_mathvariant_italic_is_noop(self):
        # italic is the default for mi; no wrapping command
        self.assertEqual(tex('<mi mathvariant="italic">x</mi>'), 'x')

    def test_mi_space_in_text_uses_text_mode(self):
        result = tex('<mi mathvariant="normal">a b</mi>')
        # Space must be preserved — either as \text{...} or with \
        self.assertIn(' ', result.replace(r'\ ', ' '))

    def test_mi_empty(self):
        # Empty mi: should not crash, returns empty string
        result = tex('<mi></mi>')
        self.assertIsInstance(result, str)

    # --- mn ---

    def test_mn_integer(self):
        self.assertEqual(tex('<mn>42</mn>'), '42')

    def test_mn_decimal(self):
        self.assertEqual(tex('<mn>3.14</mn>'), '3.14')

    def test_mn_mathvariant_bold(self):
        self.assertEqual(tex('<mn mathvariant="bold">3</mn>'), r'\mathbf{3}')

    # --- mo ---

    def test_mo_plus(self):
        self.assertEqual(tex('<mo>+</mo>'), '+')

    def test_mo_times(self):
        self.assertEqual(tex('<mo>×</mo>'), r'\times')

    def test_mo_sum_symbol(self):
        self.assertEqual(tex('<mo>∑</mo>'), r'\sum')

    def test_mo_literal_brace_open(self):
        self.assertEqual(tex('<mo>{</mo>'), r'\left\{\right.')

    def test_mo_literal_brace_open_nonstretchy(self):
        self.assertEqual(tex('<mo stretchy="false">{</mo>'), r'\{')

    def test_mo_literal_brace_close(self):
        self.assertEqual(tex('<mo>}</mo>'), r'\left.\right\}')

    def test_mo_literal_brace_close_nonstretchy(self):
        self.assertEqual(tex('<mo stretchy="false">}</mo>'), r'\}')

    def test_mo_dollar_sign(self):
        self.assertEqual(tex('<mo>$</mo>'), r'\$')

    def test_mo_hash(self):
        self.assertEqual(tex('<mo>#</mo>'), r'\#')

    def test_mo_invisible_operators_produce_no_output(self):
        # Test mo elements directly — wrapping in <math> triggers the
        # empty-element guard which returns "{}" instead of "".
        mo1 = defused_fromstring(f'<mo xmlns="{MML_NS}">\u2061</mo>')
        self.assertEqual(mml_to_tex(mo1), '')  # FUNCTION APPLICATION
        mo2 = defused_fromstring(f'<mo xmlns="{MML_NS}">\u2062</mo>')
        self.assertEqual(mml_to_tex(mo2), '')  # INVISIBLE TIMES

    # --- mtext ---

    def test_mtext_plain(self):
        result = tex('<mtext>hello</mtext>')
        self.assertIn('hello', result)
        self.assertTrue(result.startswith(r'\text{'))

    def test_mtext_escapes_special_chars(self):
        result = tex('<mtext>a_b</mtext>')
        self.assertIn(r'\_', result)

    def test_mtext_escapes_dollar(self):
        result = tex('<mtext>$5</mtext>')
        self.assertIn(r'\$', result)

    def test_mtext_escapes_hash(self):
        result = tex('<mtext>#1</mtext>')
        self.assertIn(r'\#', result)

    def test_mtext_greek_in_text(self):
        # Greek letters inside mtext are emitted as LaTeX commands outside \text{}
        result = tex('<mtext>αβ</mtext>')
        self.assertIn(r'\alpha', result)
        self.assertIn(r'\beta', result)

    def test_mtext_ascii_hyphen_between_letters_stays_in_the_text(self):
        self.assertEqual(tex('<mtext>well-known</mtext>'), r'\text{well-known}')

    def test_mtext_unicode_hyphen_between_letters_stays_in_the_text(self):
        self.assertEqual(tex('<mtext>non\u2010coding</mtext>'), r'\text{non-coding}')

    def test_mtext_en_dash_between_digits_stays_in_the_text(self):
        self.assertEqual(tex('<mtext>pages 3\u20135</mtext>'), r'\text{pages 3--5}')

    def test_mo_hyphen_between_operands_is_a_minus(self):
        self.assertEqual(tex('<mi>x</mi><mo>\u2010</mo><mn>1</mn>'), 'x-1')

    # --- mspace ---

    def test_mspace_thin(self):
        self.assertEqual(tex('<mspace width="0.1em"/>'), r'\,')

    def test_mspace_medium(self):
        self.assertEqual(tex('<mspace width="0.25em"/>'), r'\;')

    def test_mspace_em(self):
        self.assertEqual(tex('<mspace width="1em"/>'), r'\quad')

    def test_mspace_newline(self):
        self.assertEqual(tex('<mspace linebreak="newline"/>'), r'\\')

    # --- ms ---

    def test_ms_default_quotes(self):
        result = tex('<ms>dog</ms>')
        self.assertIn('dog', result)
        self.assertIn('"', result)

    def test_ms_custom_quotes(self):
        result = tex('<ms lquote="\'" rquote="\'">cat</ms>')
        self.assertIn('cat', result)
        self.assertIn("'", result)


class HandWrittenGrouping(unittest.TestCase):
    """Grouping: mrow, math, mstyle, merror, mphantom, menclose, maction, semantics."""

    def test_mrow_concatenates_children(self):
        self.assertEqual(tex('<mrow><mi>a</mi><mo>+</mo><mi>b</mi></mrow>'), 'a+b')

    def test_math_empty_returns_nonempty(self):
        # Empty math element must produce valid LaTeX (not bare $$)
        result = tex('<math></math>')
        self.assertTrue(result)  # not empty string

    def test_mstyle_passthrough(self):
        result = tex('<mstyle><mi>x</mi></mstyle>')
        self.assertEqual(result, 'x')

    def test_merror_passthrough(self):
        result = tex('<merror><mi>x</mi></merror>')
        self.assertEqual(result, 'x')

    def test_mphantom(self):
        result = tex('<mphantom><mi>x</mi></mphantom>')
        self.assertEqual(result, r'\phantom{x}')

    def test_menclose_box(self):
        result = tex('<menclose notation="box"><mi>x</mi></menclose>')
        self.assertEqual(result, r'\boxed{x}')

    def test_menclose_overline(self):
        result = tex('<menclose notation="top"><mi>x</mi></menclose>')
        self.assertEqual(result, r'\overline{x}')

    def test_menclose_radical(self):
        result = tex('<menclose notation="radical"><mi>x</mi></menclose>')
        self.assertEqual(result, r'\sqrt{x}')

    def test_menclose_cancel(self):
        result = tex('<menclose notation="updiagonalstrike"><mi>x</mi></menclose>')
        self.assertEqual(result, r'\cancel{x}')

    def test_maction_uses_first_child(self):
        result = tex('<maction><mi>a</mi><mi>b</mi></maction>')
        self.assertEqual(result, 'a')

    def test_semantics_uses_presentation(self):
        mml = """<semantics>
            <mrow><mi>x</mi><mo>+</mo><mi>y</mi></mrow>
            <annotation encoding="application/x-tex">x+y</annotation>
        </semantics>"""
        result = tex(mml)
        self.assertEqual(result, 'x+y')


class HandWrittenFractionsRoots(unittest.TestCase):
    """mfrac, msqrt, mroot."""

    def test_mfrac_basic(self):
        self.assertEqual(tex('<mfrac><mi>a</mi><mi>b</mi></mfrac>'), r'\frac{a}{b}')

    def test_mfrac_nested(self):
        result = tex('<mfrac><mfrac><mn>1</mn><mn>2</mn></mfrac><mn>3</mn></mfrac>')
        self.assertEqual(normalise(result), normalise(r'\frac{\frac{1}{2}}{3}'))

    def test_mfrac_linethickness_zero(self):
        # No fraction bar, no extra delimiters — use \genfrac
        result = tex('<mfrac linethickness="0"><mi>n</mi><mi>k</mi></mfrac>')
        self.assertIn(r'\genfrac', result)
        self.assertNotIn(r'\binom', result)

    def test_mfrac_bevelled(self):
        result = tex('<mfrac bevelled="true"><mi>a</mi><mi>b</mi></mfrac>')
        self.assertEqual(result, 'a/b')

    def test_msqrt(self):
        self.assertEqual(tex('<msqrt><mi>x</mi></msqrt>'), r'\sqrt{x}')

    def test_mroot_cube(self):
        self.assertEqual(
            tex('<mroot><mi>x</mi><mn>3</mn></mroot>'),
            r'\sqrt[3]{x}',
        )


class HandWrittenScriptsLimits(unittest.TestCase):
    """msup, msub, msubsup, munder, mover, munderover, mmultiscripts."""

    def test_msup(self):
        self.assertEqual(tex('<msup><mi>x</mi><mn>2</mn></msup>'), 'x^2')

    def test_msup_multichar_exp(self):
        result = tex('<msup><mi>x</mi><mrow><mi>a</mi><mi>b</mi></mrow></msup>')
        self.assertEqual(normalise(result), normalise('x^{ab}'))

    def test_msub(self):
        self.assertEqual(tex('<msub><mi>x</mi><mi>i</mi></msub>'), 'x_i')

    def test_msubsup(self):
        result = tex('<msubsup><mi>x</mi><mi>i</mi><mn>2</mn></msubsup>')
        self.assertEqual(normalise(result), normalise('x_i^2'))

    def test_munder_limit_op(self):
        result = tex('<munder><mo>∑</mo><mi>i</mi></munder>')
        self.assertIn(r'\sum', result)
        self.assertIn('_', result)
        self.assertNotIn(r'\underset', result)

    def test_munder_non_limit(self):
        result = tex('<munder><mi>x</mi><mi>a</mi></munder>')
        self.assertIn(r'\underset', result)

    def test_munder_underbrace(self):
        result = tex('<munder><mrow><mi>x</mi><mo>+</mo><mi>y</mi></mrow><mo>\u23df</mo></munder>')
        self.assertIn(r'\underbrace', result)

    def test_mover_accent_hat(self):
        result = tex('<mover><mi>x</mi><mo>^</mo></mover>')
        self.assertEqual(result, r'\hat{x}')

    def test_mover_accent_vec(self):
        result = tex('<mover><mi>x</mi><mo>→</mo></mover>')
        self.assertEqual(result, r'\vec{x}')

    def test_mover_accent_bar(self):
        result = tex('<mover><mi>x</mi><mo>‾</mo></mover>')
        self.assertEqual(result, r'\overline{x}')

    def test_mover_limit_op(self):
        result = tex('<mover><mo>∑</mo><mi>n</mi></mover>')
        self.assertIn(r'\sum', result)
        self.assertIn('^', result)

    def test_mover_overbrace(self):
        result = tex('<mover><mrow><mi>x</mi><mo>+</mo><mi>y</mi></mrow><mo>\u23de</mo></mover>')
        self.assertIn(r'\overbrace', result)

    def test_munderover_limit_op(self):
        result = tex('<munderover><mo>∑</mo><mi>i</mi><mi>n</mi></munderover>')
        self.assertIn(r'\sum', result)
        self.assertIn('_', result)
        self.assertIn('^', result)
        self.assertNotIn(r'\overset', result)

    def test_munderover_non_limit_stacks_vertically(self):
        # For non-limit bases, must use \overset/\underset, not bare _/^
        result = tex('<munderover><mi>x</mi><mi>a</mi><mi>b</mi></munderover>')
        self.assertIn(r'\overset', result)
        self.assertIn(r'\underset', result)

    def test_mmultiscripts_postscripts(self):
        # R_i^j  (base with one post sub + sup)
        mml = """<mmultiscripts>
            <mi>R</mi>
            <mi>i</mi><mi>j</mi>
        </mmultiscripts>"""
        result = tex(mml)
        self.assertIn('R', result)
        self.assertIn('_', result)
        self.assertIn('^', result)

    def test_mmultiscripts_prescript(self):
        # {}^X A  (one prescript sup)
        mml = """<mmultiscripts>
            <mi>A</mi>
            <mprescripts/>
            <none/><mi>X</mi>
        </mmultiscripts>"""
        result = tex(mml)
        self.assertTrue(result.startswith('{}'))
        self.assertIn('^', result)
        self.assertIn('A', result)


class HandWrittenFencedTable(unittest.TestCase):
    """mfenced and mtable."""

    def test_mfenced_default(self):
        result = tex('<mfenced><mi>x</mi></mfenced>')
        self.assertIn(r'\left(', result)
        self.assertIn(r'\right)', result)

    def test_mfenced_brackets(self):
        result = tex('<mfenced open="[" close="]"><mi>x</mi></mfenced>')
        self.assertIn(r'\left[', result)
        self.assertIn(r'\right]', result)

    def test_mfenced_curly(self):
        result = tex('<mfenced open="{" close="}"><mi>x</mi></mfenced>')
        self.assertIn(r'\left\{', result)
        self.assertIn(r'\right\}', result)

    def test_mfenced_no_delimiter(self):
        result = tex('<mfenced open="" close=""><mi>x</mi></mfenced>')
        self.assertNotIn(r'\left', result)
        self.assertNotIn(r'\right', result)

    def test_mfenced_separator(self):
        mml = '<mfenced><mi>a</mi><mi>b</mi><mi>c</mi></mfenced>'
        result = tex(mml)
        self.assertEqual(result.count(','), 2)

    def test_mtable_basic(self):
        mml = """<mtable>
            <mtr><mtd><mi>a</mi></mtd><mtd><mi>b</mi></mtd></mtr>
            <mtr><mtd><mi>c</mi></mtd><mtd><mi>d</mi></mtd></mtr>
        </mtable>"""
        result = tex(mml)
        self.assertIn(r'\begin{array}', result)
        self.assertIn(r'\end{array}', result)
        self.assertIn('&', result)

    def test_mtable_row_separator(self):
        mml = """<mtable>
            <mtr><mtd><mn>1</mn></mtd></mtr>
            <mtr><mtd><mn>2</mn></mtd></mtr>
        </mtable>"""
        result = tex(mml)
        self.assertIn(r'\\', result)
        self.assertNotIn(r'\\{}', result)

    def test_mtable_col_spec(self):
        mml = """<mtable>
            <mtr><mtd><mn>1</mn></mtd><mtd><mn>2</mn></mtd><mtd><mn>3</mn></mtd></mtr>
        </mtable>"""
        result = tex(mml)
        self.assertIn('{ccc}', result)


class HandWrittenSpecialCases(unittest.TestCase):
    """Edge cases, control-word absorption, function application, whitespace."""

    def test_join_prevents_ctrl_word_absorption(self):
        # \pi followed by x must not produce \pix
        result = tex('<mrow><mi>π</mi><mi>x</mi></mrow>')
        self.assertNotIn(r'\pix', result)
        self.assertIn(r'\pi', result)

    def test_join_pi_z(self):
        result = tex('<mrow><mi>π</mi><mi>z</mi></mrow>')
        self.assertNotIn(r'\piz', result)

    def test_join_ln_x(self):
        # \ln followed by x — must not merge into \lnx
        result = tex('<mrow><mi>ln</mi><mi>x</mi></mrow>')
        self.assertNotIn(r'\lnx', result)
        self.assertIn(r'\ln', result)

    def test_function_application_u2061_multi_char(self):
        # Multi-char unknown function + U+2061 → \operatorname{...}
        result = tex('<mrow><mi>foo</mi><mo>\u2061</mo><mi>x</mi></mrow>')
        self.assertIn(r'\operatorname{foo}', result)

    def test_function_application_u2061_known_function(self):
        # \ln + U+2061: should NOT be re-wrapped as \operatorname
        result = tex('<mrow><mi>ln</mi><mo>\u2061</mo><mi>x</mi></mrow>')
        self.assertNotIn(r'\operatorname', result)
        self.assertIn(r'\ln', result)

    def test_function_application_u2061_single_char_variable(self):
        # Single-char variable + U+2061: leave as-is (could be function, could be product)
        result = tex('<mrow><mi>f</mi><mo>\u2061</mo><mi>x</mi></mrow>')
        self.assertNotIn(r'\operatorname', result)

    def test_double_script_protection_msup(self):
        # x_i^2 is fine; x_i^2^3 would be double-script
        result = tex('<msup><msub><mi>x</mi><mi>i</mi></msub><mn>2</mn></msup>')
        self.assertIn('x', result)
        self.assertIn('_', result)
        self.assertIn('^', result)

    def test_render_mathml_inline(self):
        elem = parse('<math><mi>x</mi></math>')
        result = render_mathml(elem, display=False)
        self.assertTrue(result.startswith('$'))
        self.assertTrue(result.endswith('$'))
        self.assertNotIn('$$', result)

    def test_render_mathml_display(self):
        elem = parse('<math><mi>x</mi></math>')
        result = render_mathml(elem, display=True)
        self.assertTrue(result.startswith('$$'))
        self.assertTrue(result.endswith('$$'))

    def test_render_mathml_empty(self):
        elem = parse('<math></math>')
        # Empty math should not return bare "$$$$"
        result = render_mathml(elem, display=False)
        self.assertNotEqual(result, '$$')


class HandWrittenPublisherSymbols(unittest.TestCase):
    """Operators, letters and an accent found in publishers' MathML: each keeps its symbol."""

    def test_operator_or_relation_keeps_its_symbol(self):
        for symbol, expected in [
            ('∗', 'a*b'),
            ('\u204e', 'a*b'),
            ('⋅', r'a\cdot{}b'),
            ('⋄', r'a\diamond{}b'),
            ('△', r'a\triangle{}b'),
            ('⩽', r'a\leqslant{}b'),
            ('⩾', r'a\geqslant{}b'),
            ('≢', r'a\not\equiv{}b'),
            ('≁', r'a\nsim{}b'),
            ('≜', r'a\triangleq{}b'),
            ('∣', r'a\mid{}b'),
            ('∖', r'a\setminus{}b'),
            ('↗', r'a\nearrow{}b'),
            ('↘', r'a\searrow{}b'),
            ('⇀', r'a\rightharpoonup{}b'),
            ('↛', r'a\nrightarrow{}b'),
        ]:
            with self.subTest(symbol=symbol):
                self.assertEqual(tex(f'<mi>a</mi><mo>{symbol}</mo><mi>b</mi>'), expected)

    def test_quantifier_and_set_minus_in_an_identifier(self):
        self.assertEqual(tex('<mi mathvariant="normal">∀</mi><mi>v</mi>'), r'\forall{}v')
        self.assertEqual(tex('<mi>C</mi><mi mathvariant="normal">∖</mi><mi>D</mi>'), r'C\setminus{}D')

    def test_union_and_intersection_take_their_limits(self):
        self.assertEqual(tex('<munder><mo>⋃</mo><mi>x</mi></munder>'), r'\bigcup_x')
        self.assertEqual(tex('<munder><mo>⋂</mo><mi>x</mi></munder>'), r'\bigcap_x')

    def test_letter_keeps_its_symbol(self):
        for letter, expected in [('ϖ', r'\varpi'), ('ϒ', r'\Upsilon'), ('ħ', r'\hbar'), ('Ī', r'\bar{I}')]:
            with self.subTest(letter=letter):
                self.assertEqual(tex(f'<mi>{letter}</mi>'), expected)

    def test_superscript_asterisk_operator(self):
        self.assertEqual(tex('<msup><mi>Π</mi><mo>∗</mo></msup>'), r'\Pi^{*}')

    def test_left_right_arrow_above(self):
        self.assertEqual(
            tex('<mover accent="true"><mi mathvariant="bold">K</mi><mo>\u20e1</mo></mover>'),
            r'\overleftrightarrow{\mathbf{K}}',
        )

    def test_dot_operator_over_a_base_is_still_the_dot_accent(self):
        self.assertEqual(tex('<mover accent="true"><mi>x</mi><mo>⋅</mo></mover>'), r'\dot{x}')


class HandWrittenFencesPercentAndBoldSymbols(unittest.TestCase):
    """A closing fence TeX accepts, an escaped percent sign, and bold Greek letters."""

    def test_mfenced_closing_angle_bracket_is_a_delimiter_after_right(self):
        self.assertEqual(
            tex('<mfenced open="|" close="\u232a"><mi>x</mi></mfenced>'),
            r'\left|x\right\rangle',
        )

    def test_mfenced_closing_divides_sign_is_a_vertical_bar_after_right(self):
        self.assertEqual(
            tex('<mfenced open="(" close="\u2223"><mi>x</mi></mfenced>'),
            r'\left(x\right|',
        )

    def test_mfenced_opening_divides_sign_is_a_vertical_bar_after_left(self):
        self.assertEqual(tex('<mfenced open="∣" close=")"><mi>x</mi></mfenced>'), r'\left|x\right)')

    def test_mfenced_cjk_angle_brackets_are_delimiters_on_either_side(self):
        self.assertEqual(tex('<mfenced open="〈" close="〉"><mi>x</mi></mfenced>'), r'\left\langle{}x\right\rangle')
        self.assertEqual(tex('<mfenced open="〉" close="〈"><mi>x</mi></mfenced>'), r'\left\rangle{}x\right\langle')

    def test_mfenced_parallel_sign_is_a_norm_bar(self):
        self.assertEqual(tex('<mfenced open="∥" close="∥"><mi>x</mi></mfenced>'), r'\left\|x\right\|')

    def test_mfenced_unmapped_fence_is_written_as_printed_beside_a_null_delimiter(self):
        self.assertEqual(tex('<mfenced open="«" close=")"><mi>x</mi></mfenced>'), r'\text{«}\left.x\right)')

    def test_mfenced_empty_side_is_a_null_delimiter(self):
        self.assertEqual(tex('<mfenced open="{" close=""><mi>x</mi></mfenced>'), r'\left\{x\right.')

    def test_mfenced_with_no_tex_delimiter_on_either_side_is_unsized(self):
        self.assertEqual(tex('<mfenced open="«" close="»"><mi>x</mi></mfenced>'), r'\text{«}x\text{»}')

    def test_mfenced_unmapped_separator_is_written_as_printed(self):
        self.assertEqual(tex('<mfenced separators="；"><mi>a</mi><mi>b</mi></mfenced>'), r'\left(a\text{；} b\right)')

    def test_percent_sign_in_a_bold_identifier_is_escaped_once_inside_the_font(self):
        self.assertEqual(tex('<mi mathvariant="bold">a%</mi>'), r'\mathbf{a\%}')

    def test_bold_symbol_identifier_is_bold_symbol(self):
        self.assertEqual(tex('<mi mathvariant="bold">∇</mi>'), r'\boldsymbol{\nabla}')
        self.assertEqual(tex('<mi mathvariant="bold">∂</mi>'), r'\boldsymbol{\partial}')

    def test_bold_percent_sign_is_bold_symbol_in_a_number_as_in_an_identifier(self):
        self.assertEqual(tex('<mn mathvariant="bold">%</mn>'), r'\boldsymbol{\%}')
        self.assertEqual(tex('<mi mathvariant="bold">%</mi>'), r'\boldsymbol{\%}')

    def test_percent_sign_in_an_identifier_is_escaped(self):
        self.assertEqual(tex('<mn>2.5</mn><mi>%</mi><mi>a</mi>'), r'2.5\%a')

    def test_percent_sign_in_a_number_is_escaped(self):
        self.assertEqual(tex('<mn>97.5%</mn>'), r'97.5\%')

    def test_bold_greek_letter_is_bold_symbol(self):
        self.assertEqual(tex('<mi mathvariant="bold">Λ</mi>'), r'\boldsymbol{\Lambda}')

    def test_bold_italic_greek_letter_is_bold_symbol(self):
        self.assertEqual(tex('<mi mathvariant="bold-italic">σ</mi>'), r'\boldsymbol{\sigma}')

    def test_italic_greek_letter_is_unchanged(self):
        self.assertEqual(tex('<mi mathvariant="italic">θ</mi>'), r'\theta')


class HandWrittenKeptAsPrinted(unittest.TestCase):
    """A character with no LaTeX mapping is written as printed and reported; the token check."""

    def test_unmapped_operator_is_written_as_printed(self):
        self.assertEqual(tex('<mi>a</mi><mo>⊸</mo><mi>b</mi>'), r'a\text{⊸}b')

    def test_unmapped_character_in_an_accent_position_is_written_as_printed(self):
        self.assertEqual(tex('<mover accent="true"><mi>p</mi><mo>®</mo></mover>'), r'\overset{\text{®}}{p}')

    def test_unmapped_character_in_mtext_is_written_as_printed(self):
        self.assertEqual(tex('<mtext>a ✓ b</mtext>'), r'\text{a ✓ b}')

    def test_kept_as_printed_names_the_character_and_its_token(self):
        self.assertEqual(
            kept_as_printed(parse('<mover accent="true"><mi>p</mi><mo>®</mo></mover>')),
            [TokenChar('®', 'math/mover[1]/mo[2]')],
        )

    def test_kept_as_printed_is_empty_for_a_mapped_accent(self):
        self.assertEqual(kept_as_printed(parse('<mover accent="true"><mi>x</mi><mo>¯</mo></mover>')), [])

    def test_check_passes_on_a_mapped_formula(self):
        math = parse('<msup><mi>x</mi><mi>α</mi></msup><mo>⩽</mo><mi>sin</mi><mn>2</mn>')
        self.assertEqual(unaccounted_tokens(math, r'x^{\alpha}\leqslant\sin 2'), [])

    def test_check_passes_on_a_character_kept_as_printed(self):
        math = parse('<mover accent="true"><mi>p</mi><mo>®</mo></mover>')
        self.assertEqual(unaccounted_tokens(math, r'\overset{\text{®}}{p}'), [])

    def test_check_fails_on_a_dropped_token(self):
        math = parse('<mover accent="true"><mi>p</mi><mo>®</mo></mover>')
        self.assertEqual(unaccounted_tokens(math, r'\overset{\text{}}{p}'), [TokenChar('®', 'math/mover[1]/mo[2]')])

    def test_kept_as_printed_names_an_mfenced_fence_and_separator_by_attribute(self):
        math = parse('<mfenced open="«" separators="；"><mi>a</mi><mi>b</mi></mfenced>')
        self.assertEqual(
            kept_as_printed(math),
            [TokenChar('«', 'math/mfenced[1]@open'), TokenChar('；', 'math/mfenced[1]@separators')],
        )

    def test_kept_as_printed_names_the_quotes_of_an_ms(self):
        math = parse('<ms lquote="«" rquote="»">a</ms>')
        self.assertEqual(
            kept_as_printed(math), [TokenChar('«', 'math/ms[1]@lquote'), TokenChar('»', 'math/ms[1]@rquote')]
        )

    def test_check_fails_on_a_dropped_fence(self):
        math = parse('<mfenced open="〈" close="〉"><mi>x</mi></mfenced>')
        self.assertEqual(unaccounted_tokens(math, r'x\right\rangle'), [TokenChar('〈', 'math/mfenced[1]@open')])

    def test_check_passes_on_an_extensible_arrow_over_or_under_a_label(self):
        over = parse('<mover><mo>→</mo><mi>f</mi></mover>')
        self.assertEqual(mml_to_tex(over).strip(), r'\xrightarrow{f}')
        self.assertEqual(unaccounted_tokens(over, r'\xrightarrow{f}'), [])
        under = parse('<munder><mo>→</mo><mi>f</mi></munder>')
        self.assertEqual(mml_to_tex(under).strip(), r'\xrightarrow[f]{}')
        self.assertEqual(unaccounted_tokens(under, r'\xrightarrow[f]{}'), [])

    def test_command_before_a_letter_is_separated_from_it(self):
        fenced = parse('<mfenced open="⌈" close="⌉"><mi>x</mi></mfenced>')
        self.assertEqual(mml_to_tex(fenced).strip(), r'\left\lceil{}x\right\rceil')
        self.assertEqual(unaccounted_tokens(fenced, mml_to_tex(fenced)), [])
        root = parse('<msqrt><mi>α</mi><mi>x</mi></msqrt>')
        self.assertEqual(mml_to_tex(root).strip(), r'\sqrt{\alpha{}x}')
        self.assertEqual(unaccounted_tokens(root, mml_to_tex(root)), [])


class HandWrittenTextSpecials(unittest.TestCase):
    r"""Each TeX special in text is escaped inside its \text{}."""

    def test_tex_special_in_mtext_is_escaped_in_the_text(self):
        for special, escaped in [
            ('#', r'\#'),
            ('$', r'\$'),
            ('%', r'\%'),
            ('&amp;', r'\&'),
            ('_', r'\_'),
            ('{', r'\{'),
            ('}', r'\}'),
            ('~', r'\textasciitilde{}'),
            ('^', r'\^{}'),
            ('\\', r'\textbackslash{}'),
        ]:
            with self.subTest(special=special):
                self.assertEqual(tex(f'<mtext>a{special}b</mtext>'), r'\text{a' + escaped + 'b}')


class HandWrittenUnpairedFences(unittest.TestCase):
    r"""A sized fence with no partner in its group or cell is paired with a null delimiter."""

    def test_opening_brace_before_a_table_is_closed_by_a_null_delimiter(self):
        self.assertEqual(
            tex('<mo>{</mo><mtable><mtr><mtd><mi>a</mi></mtd></mtr><mtr><mtd><mi>b</mi></mtd></mtr></mtable>'),
            '\\left\\{\\begin{array}{c}\na \\\\\nb\n\\end{array}\\right.',
        )

    def test_lone_opening_parenthesis_is_closed_at_the_end_of_its_row(self):
        self.assertEqual(tex('<mo>(</mo><mi>x</mi>'), r'\left(x\right.')

    def test_lone_closing_parenthesis_is_opened_at_the_start_of_its_row(self):
        self.assertEqual(tex('<mi>x</mi><mo>)</mo><mi>y</mi>'), r'\left.x\right)y')

    def test_fences_paired_across_nested_rows_are_left_as_they_are(self):
        self.assertEqual(tex('<mrow><mo>(</mo><mi>a</mi></mrow><mo>)</mo>'), r'\left(a\right)')

    def test_fence_in_a_fraction_is_paired_inside_its_braces(self):
        self.assertEqual(
            tex('<mfrac><mrow><mo>(</mo><mi>a</mi></mrow><mi>b</mi></mfrac><mo>)</mo>'),
            r'\left.\frac{\left(a\right.}{b}\right)',
        )

    def test_fence_opened_in_one_table_cell_and_closed_in_another_is_paired_in_each(self):
        self.assertEqual(
            tex('<mtable><mtr><mtd><mo>[</mo><mi>a</mi></mtd><mtd><mi>b</mi><mo>]</mo></mtd></mtr></mtable>'),
            '\\begin{array}{cc}\n\\left[a \\right.&\\left. b\\right]\n\\end{array}',
        )


class HandWrittenOperatorAndTokenSpecials(unittest.TestCase):
    """An operator or token that is TeX syntax is written so it means itself."""

    def test_backslash_operator_is_backslash(self):
        self.assertEqual(tex('<mi>A</mi><mo>\\</mo><mo>\\</mo><mi>B</mi>'), r'A\backslash\backslash{}B')

    def test_tilde_operator_is_sim(self):
        self.assertEqual(tex('<mi>a</mi><mo>~</mo><mn>2</mn>'), r'a\sim2')

    def test_tex_specials_in_an_identifier_are_escaped(self):
        self.assertEqual(tex('<mi>#_&amp;</mi>'), r'\#\_\&')

    def test_tex_specials_in_a_number_are_escaped(self):
        self.assertEqual(tex('<mn>$1{0}</mn>'), r'\$1\{0\}')

    def test_tex_specials_in_a_bold_number_are_escaped_inside_the_font(self):
        self.assertEqual(tex('<mn mathvariant="bold">#1</mn>'), r'\mathbf{\#1}')

    def test_brace_an_identifier_already_escapes_is_kept(self):
        self.assertEqual(tex(r'<mi>\{</mi>'), r'\{')

    def test_underscore_an_identifier_already_escapes_is_kept(self):
        self.assertEqual(tex(r'<mi>\_</mi>'), r'\_')

    def test_special_after_an_escaped_backslash_in_an_identifier_is_escaped(self):
        self.assertEqual(tex(r'<mi>\\_</mi>'), r'\\\_')


class HandWrittenSymbolsOnceKeptAsPrinted(unittest.TestCase):
    """Symbols found as printed in stored articles' formulas: each now has its LaTeX, and the check accounts for it."""

    def test_operator_or_relation_between_operands(self):
        for symbol, expected in [
            ('\u2010', 'a-b'),
            ('\u2013', r'a\text{--}b'),
            ('\u2014', r'a\text{---}b'),
            ('\u220a', r'a\in{}b'),
            ('\u2215', 'a/b'),
            ('\u2219', r'a\bullet{}b'),
            ('\u2022', r'a\bullet{}b'),
            ('\u2245', r'a\cong{}b'),
            ('\u2273', r'a\gtrsim{}b'),
            ('\u2299', r'a\odot{}b'),
            ('\u22c6', r'a\star{}b'),
            ('\u21c9', r'a\rightrightarrows{}b'),
            ('\u21cc', r'a\rightleftharpoons{}b'),
            ('\u27f6', r'a\longrightarrow{}b'),
            ('\uff1c', 'a<b'),
            ('\uff1e', 'a>b'),
        ]:
            with self.subTest(symbol=symbol):
                math = parse(f'<mi>a</mi><mo>{symbol}</mo><mi>b</mi>')
                self.assertEqual(mml_to_tex(math).strip(), expected)
                self.assertEqual(unaccounted_tokens(math, expected), [])
                self.assertEqual(kept_as_printed(math), [])

    def test_quantifier_before_its_variable(self):
        math = parse('<mo>\u2203</mo><mi>w</mi>')
        self.assertEqual(mml_to_tex(math).strip(), r'\exists{}w')
        self.assertEqual(unaccounted_tokens(math, r'\exists{}w'), [])

    def test_increment_as_the_base_of_a_subscript(self):
        math = parse('<msub><mo>\u2206</mo><mi>i</mi></msub>')
        self.assertEqual(mml_to_tex(math).strip(), r'\Delta_i')
        self.assertEqual(unaccounted_tokens(math, r'\Delta_i'), [])

    def test_white_star_as_a_superscript(self):
        math = parse('<msup><mi>g</mi><mo>\u2606</mo></msup>')
        self.assertEqual(mml_to_tex(math).strip(), r'g^{\star}')
        self.assertEqual(unaccounted_tokens(math, r'g^{\star}'), [])

    def test_frown_over_a_base(self):
        math = parse('<mover accent="true"><mi>R</mi><mo>\u2322</mo></mover>')
        self.assertEqual(mml_to_tex(math).strip(), r'\overset{\frown}{R}')
        self.assertEqual(unaccounted_tokens(math, r'\overset{\frown}{R}'), [])

    def test_sharp_as_an_identifier(self):
        math = parse('<mi mathvariant="normal">\u266f</mi>')
        self.assertEqual(mml_to_tex(math).strip(), r'\sharp')
        self.assertEqual(unaccounted_tokens(math, r'\sharp'), [])

    def test_circled_plus_alone_and_with_a_limit(self):
        alone = parse('<mo>\u2a01</mo>')
        self.assertEqual(mml_to_tex(alone).strip(), r'\bigoplus')
        self.assertEqual(unaccounted_tokens(alone, r'\bigoplus'), [])
        limited = parse('<munder><mo>\u2a01</mo><mi>x</mi></munder>')
        self.assertEqual(mml_to_tex(limited).strip(), r'\bigoplus_x')
        self.assertEqual(unaccounted_tokens(limited, r'\bigoplus_x'), [])

    def test_subscript_digit_after_a_letter(self):
        for digit, expected in [('\u2081', r'\beta{}_{1}'), ('\u2082', r'\beta{}_{2}')]:
            with self.subTest(digit=digit):
                math = parse(f'<mi>\u03b2</mi><mo>{digit}</mo>')
                self.assertEqual(mml_to_tex(math).strip(), expected)
                self.assertEqual(unaccounted_tokens(math, expected), [])

    def test_cjk_angle_brackets_around_an_operand(self):
        math = parse('<mo>\u3008</mo><mi>I</mi><mo>\u3009</mo>')
        self.assertEqual(mml_to_tex(math).strip(), r'\langle{}I\rangle')
        self.assertEqual(unaccounted_tokens(math, r'\langle{}I\rangle'), [])

    def test_micro_sign_angstrom_letter_and_omicron_as_identifiers(self):
        for letter, expected in [('µ', r'\mu'), ('Å', r'\text{\AA}'), ('ο', 'o')]:
            with self.subTest(letter=letter):
                math = parse(f'<mi>{letter}</mi>')
                self.assertEqual(mml_to_tex(math).strip(), expected)
                self.assertEqual(kept_as_printed(math), [])

    def test_micro_sign_angstrom_letter_and_omicron_in_text(self):
        for letter, expected in [
            ('µ', r'\text{5 }\mu\text{m}'),
            ('Å', r'\text{5 }\text{\AA}\text{m}'),
            ('ο', r'\text{5 }o\text{m}'),
        ]:
            with self.subTest(letter=letter):
                math = parse(f'<mtext>5 {letter}m</mtext>')
                self.assertEqual(mml_to_tex(math).strip(), expected)
                self.assertEqual(kept_as_printed(math), [])

    def test_vertical_curly_bracket_under_a_base(self):
        math = parse('<munder accentunder="true"><mfrac><mi>a</mi><mi>b</mi></mfrac><mo>\ufe38</mo></munder>')
        self.assertEqual(mml_to_tex(math).strip(), r'\underbrace{\frac{a}{b}}')
        self.assertEqual(unaccounted_tokens(math, r'\underbrace{\frac{a}{b}}'), [])
        self.assertEqual(kept_as_printed(math), [])


class HandWrittenMathvariant(unittest.TestCase):
    """mathvariant attribute on mi / mn."""

    def test_mi_double_struck(self):
        result = tex('<mi mathvariant="double-struck">R</mi>')
        self.assertIn(r'\mathbb{R}', result)

    def test_mi_script(self):
        result = tex('<mi mathvariant="script">F</mi>')
        self.assertIn(r'\mathcal{F}', result)

    def test_mi_fraktur(self):
        result = tex('<mi mathvariant="fraktur">g</mi>')
        self.assertIn(r'\mathfrak{g}', result)

    def test_mi_monospace(self):
        result = tex('<mi mathvariant="monospace">x</mi>')
        self.assertIn(r'\mathtt{x}', result)

    def test_mi_sans_serif(self):
        result = tex('<mi mathvariant="sans-serif">x</mi>')
        self.assertIn(r'\mathsf{x}', result)


# ---------------------------------------------------------------------------
# Tier 2: Data-driven regression tests from grading.jsonl
# ---------------------------------------------------------------------------


def _load_regression_cases():
    """Load golden expected outputs for W3C regression tests.

    Source: tests/golden.json — generated by tests/regenerate_golden.py.
    The golden file records current converter output for all W3C test cases
    that were judged correct in human grading.  Regenerate it intentionally
    when the converter is improved:

        python3 tests/regenerate_golden.py
    """
    golden = Path(__file__).parent / 'golden.json'
    if not golden.exists():
        return []
    return list(json.loads(golden.read_text()).items())


def _build_regression_test(test_id: str, expected_latex: str):
    """Factory for a single regression test method."""

    def test_method(self):
        mml_path = Path(__file__).parent / 'w3c_mml' / (test_id + '.mml')
        if not mml_path.exists():
            self.fail(f'MML file missing: {mml_path}')
        mml_bytes = mml_path.read_bytes()
        root = defused_fromstring(mml_bytes.decode('utf-8', errors='replace'))
        # Find <math> element whether or not wrapped in XHTML
        math_elem = None
        tag = root.tag
        local = tag.split('}', 1)[1] if '}' in tag else tag
        if local == 'math':
            math_elem = root
        else:
            for elem in root.iter(f'{{{MML_NS}}}math'):
                math_elem = elem
                break
            if math_elem is None:
                for elem in root.iter('math'):
                    math_elem = elem
                    break
        if math_elem is None:
            self.skipTest('Could not find <math> element')
        assert math_elem is not None
        result = normalise(mml_to_tex(math_elem).strip())
        expected = normalise(expected_latex)
        self.assertEqual(result, expected, msg=f'Test: {test_id}')

    test_method.__name__ = f'test_{test_id.replace("/", "_").replace("-", "_")}'
    return test_method


class RegressionW3C(unittest.TestCase):
    """Re-run the converter on cached W3C MML files and check the output.

    Compares against the latex output that was judged correct in human
    grading.
    """


# Dynamically attach one test method per graded case.
for _test_id, _expected in _load_regression_cases():
    _method = _build_regression_test(_test_id, _expected)
    setattr(RegressionW3C, _method.__name__, _method)


class FixtureMathInvariants(unittest.TestCase):
    """Every <math> of the fixtures: its LaTeX accounts for each token, and names each character kept as printed."""

    def test_every_fixture_math_is_accounted_for_and_lists_each_non_ascii_character_it_writes(self):
        tests_dir = Path(__file__).parent
        paths = sorted(tests_dir.glob('w3c_mml/**/*.mml')) + sorted(tests_dir.glob('fixtures/**/*.xml'))
        maths = [
            (path, elem)
            for path in paths
            for elem in defused_fromstring(path.read_bytes()).iter()
            if elem.tag in ('math', f'{{{MML_NS}}}math')
        ]
        self.assertTrue(maths)
        for i, (path, math) in enumerate(maths):
            with self.subTest(fixture=path.relative_to(tests_dir).as_posix(), math=i):
                latex = mml_to_tex(math)
                self.assertEqual(unaccounted_tokens(math, latex), [])
                listed = {tc.char for tc in kept_as_printed(math)}
                self.assertEqual({ch for ch in latex if not ch.isascii()} - listed, set())


# ---------------------------------------------------------------------------
# Tier 3: pdflatex smoke tests
# ---------------------------------------------------------------------------

# Gather a representative sample of LaTeX expressions to compile.
_COMPILE_SAMPLES = [
    r'\frac{a}{b}',
    r'x^2 + y^2 = z^2',
    r'\int_0^\infty e^{-x}\,\mathrm{d}x',
    r'\sum_{i=1}^{n} i = \frac{n(n+1)}{2}',
    r'\sqrt[3]{x+y}',
    r'\begin{array}{cc} a & b \\\\ c & d \end{array}',
    r'\left(\frac{x}{y}\right)^2',
    r'\overset{\mathrm{over}}{\mathrm{BASE}}',
    r'\underset{i \in S}{\min}\, f(i)',
    r'\mathbf{A}_{ij} = \delta_{ij}',
    r'\genfrac{}{}{0pt}{}{n}{k}',
    r'\operatorname{myFunc}(x)',
    r'\cancel{(a-3)}',
]

LATEX_TEMPLATE = r"""\documentclass{article}
\usepackage{amsmath,amssymb,cancel}
\usepackage[margin=8pt,paperwidth=500pt,paperheight=300pt]{geometry}
\pagestyle{empty}
\begin{document}
$BODY$
\end{document}
"""


def _compile_latex(latex: str) -> bool:
    doc = LATEX_TEMPLATE.replace('BODY', latex)
    with tempfile.TemporaryDirectory() as td:
        tex_file = Path(td) / 'expr.tex'
        tex_file.write_text(doc)
        subprocess.run(
            ['pdflatex', '-interaction=nonstopmode', '-halt-on-error', 'expr.tex'],
            cwd=td,
            capture_output=True,
            timeout=20,
            check=False,
        )
        return (Path(td) / 'expr.pdf').exists()


def _make_compile_test(latex: str) -> Callable[[unittest.TestCase], None]:
    def t(self: unittest.TestCase) -> None:
        self.assertTrue(_compile_latex(latex), msg=f'pdflatex failed for: {latex!r}')

    t.__name__ = 'test_compile_' + re.sub(r'[^a-zA-Z0-9]', '_', latex)[:40]
    return t


@unittest.skipUnless(shutil.which('pdflatex'), 'pdflatex not on PATH')
class CompileSmoke(unittest.TestCase):
    """Smoke-test: each sample expression must compile without error."""


for _latex in _COMPILE_SAMPLES:
    _method = _make_compile_test(_latex)
    setattr(CompileSmoke, _method.__name__, _method)


if __name__ == '__main__':
    unittest.main(verbosity=2)
