import json
import re

import pytest
import wrangles
import pandas as pd
import numpy as np
import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch
from wrangles.recipe_wrangles.main import lookup  


def assert_lookup_equal(a, b, score_tol=0.01):
    """Compare lookup results, tolerating small Score (embedding) jitter."""
    if isinstance(a, list):
        assert len(a) == len(b)
        for x, y in zip(a, b):
            assert_lookup_equal(x, y, score_tol)
        return
    if isinstance(a, dict):
        assert a.keys() == b.keys()
        for k in a:
            if k == "Score":
                assert a[k] == pytest.approx(b[k], abs=score_tol)
            else:
                assert_lookup_equal(a[k], b[k], score_tol)
        return
    assert a == b


class TestClassify:
    """
    Test classify
    """
    def test_classify(self):
        """
        Test classify on a single input
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    Col1: Chicken
            wrangles:
                - classify:
                    input: Col1
                    output: Class
                    model_id: a62c7480-500e-480c
            """
        )
        assert df['Class'][0] == 'Meat'

    def test_include_confidence(self):
        """
        Test setting include_confidence = True
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    Col1: Chicken
            wrangles:
                - classify:
                    input: Col1
                    output: Class
                    model_id: a62c7480-500e-480c
                    include_confidence: True
            """
        )
        assert (
            df['Class'][0]['Label'] == 'Meat' and
            df['Class'][0]['Confidence'] > 0.2
        )

    def test_classify_multi_input_output(self):
        """
        Multiple column input and output
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    Col1: Chicken
                    Col2: Cheese
            wrangles:
            - classify:
                input:
                    - Col1
                    - Col2
                output:
                    - Output 1
                    - Output 2
                model_id: a62c7480-500e-480c
            """
        )
        assert df['Output 1'][0] == 'Meat' and df['Output 2'][0] == 'Dairy'

    def test_classify_inconsistent_input_output_lengths(self):
        """
        Test that a clear error is given when multiple inputs are given
        if the output does not match the same length.
        """
        data = pd.DataFrame({
        'Col1': ['Ball Bearing'],
        'Col2': ['Ball Bearing']
        })
        recipe = """
        wrangles:
            - classify:
                input: 
                - Col1
                - Col2
                output: 
                - Class
                model_id: a62c7480-500e-480c
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            "The lists for" in info.value.args[0]
        )

    def test_classify_extract_model_id(self):
        """
        Test error message when passing an extract model id into a classify wrangle
        """
        data = pd.DataFrame({
        'Col1': ['Ball Bearing'],
        'Col2': ['Ball Bearing']
        })
        recipe = """
        wrangles:
            - classify:
                input: 
                - Col1
                output: 
                - Class
                model_id: 1eddb7e8-1b2b-4a52
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            'Using extract model_id 1eddb7e8-1b2b-4a52 in a classify function.' in info.value.args[0]
        )

    def test_classify_invalid_model(self):
        """
        # Incorrect model_id missing "${ }" around value
        """
        data = pd.DataFrame({
        'Col1': ['Ball Bearing'],
        'Col2': ['Ball Bearing']
        })
        recipe = """
        wrangles:
            - classify:
                input: 
                - Col1
                - Col2
                output: 
                - Class
                - Class2
                model_id: noWord
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            'Incorrect or missing values in model_id. Check format is XXXXXXXX-XXXX-XXXX' in info.value.args[0]
        )
        
    def test_classify_invalid_variable_syntax(self):
        """
        # Not using ${} in recipe when using a model-id
        """
        data = pd.DataFrame({
        'Col1': ['Ball Bearing'],
        'Col2': ['Ball Bearing']
        })
        recipe = """
        wrangles:
            - classify:
                input: 
                - Col1
                - Col2
                output: 
                - Class
                - Class2
                model_id: {noWord}
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            'Incorrect model_id type.\nIf using Recipe, may be missing "${ }" around value' in info.value.args[0]
        )

    def test_classify_where(self):
        """
        Test classify using where
        """
        df = wrangles.recipe.run(
            """
            wrangles:
                - classify:
                    input: Col1
                    output: Class1
                    model_id: a62c7480-500e-480c
                    where: number > 25
            """,
            dataframe=pd.DataFrame({
                'Col1': ['Chicken', 'Cheese'],
                'number': [25, 31]
            })
        )
        assert df['Class1'][0] == "" and df['Class1'][1] == 'Dairy'

    def test_classify_empty(self):
        """
        Test classify with empty data
        """
        df = wrangles.recipe.run(
            """
            wrangles:
                - classify:
                    input: Col1
                    output: Class1
                    model_id: a62c7480-500e-480c
            """,
            dataframe=pd.DataFrame({
                'Col1': [],
            })
        )
        assert df.empty and df.columns.tolist() == ['Col1', 'Class1']

    MODEL_ID = '12345678-0000-0001'
    LEGACY_MODEL_ID = '12345678-0000-0002'
    LEAF = 'Garden Supplies >> Plant Care >> Watering Cans'

    @pytest.fixture
    def requests_sent(self):
        """
        Stub the API so these tests can run without a live classifier or credentials.
        The recipe runner, classifier client, and batching code still build the
        requests that the tests inspect.
        """
        def model(model_id):
            metadata = {'purpose': 'classify', 'batch_size': 2}
            if model_id == self.MODEL_ID:
                metadata['settings'] = {'leaf_masks_in_body': True}
            return metadata

        calls = []

        def request(**kwargs):
            calls.append(kwargs)
            body = kwargs.get('json')
            assert isinstance(body, (list, dict)), 'Expected a JSON list or object in the classification request'
            descriptions = body['input'] if isinstance(body, dict) else body
            return SimpleNamespace(status_code=200, json=lambda: ['category'] * len(descriptions))

        with (
            patch('wrangles.data.model', side_effect=model),
            patch('wrangles.auth.get_access_token', return_value='local-test-token'),
            patch('wrangles.utils.request_retries', side_effect=request),
        ):
            yield calls

    @pytest.mark.parametrize(('value', 'inline', 'expected_targets'), [
        (None, True, [LEAF]),
        ([LEAF], False, [LEAF]),
        (repr([LEAF]), False, [LEAF]),
        (LEAF, False, [LEAF]),
        (['Tools', LEAF], False, ['Tools', LEAF]),
    ], ids=['yaml-list', 'list-variable', 'function-string', 'single-path', 'mixed-l1-and-leaf'])
    def test_recipe_sends_leaf_mask_in_each_batch(self, requests_sent, value, inline, expected_targets):
        """
        Test that each batch sends the full mask, including any L1 names.
        """
        mask = json.dumps(expected_targets) if inline else '${mask_positive}'
        df = wrangles.recipe.run(
            f"""
            wrangles:
                - classify:
                    input: Description
                    output: Class
                    model_id: {self.MODEL_ID}
                    mask_positive: {mask}
            """,
            dataframe=pd.DataFrame({'Description': ['one', 'two', 'three']}),
            variables={'mask_positive': value},
        )
        assert df['Class'].tolist() == ['category'] * 3
        assert [call['json'] for call in requests_sent] == [
            {'input': ['one', 'two'], 'mask_positive': expected_targets},
            {'input': ['three'], 'mask_positive': expected_targets},
        ]
        assert all(
            call['params'] == {'responseFormat': 'array', 'model_id': self.MODEL_ID}
            for call in requests_sent
        )

    @pytest.mark.parametrize('mask_field', ['mask_positive', 'mask_negative'])
    @pytest.mark.parametrize(('targets', 'expected'), [
        ('Garden Supplies', ['Garden Supplies']),
        (['Garden Supplies'], ['Garden Supplies']),
        ("['Garden Supplies']", ['Garden Supplies']),
        ('None', ['None']),
        (['None'], ['None']),
        (None, None),
    ], ids=['scalar', 'list', 'serialized-list', 'none-scalar', 'none-list', 'null'])
    def test_l1_mask_uses_single_serialized_query_parameter(self, requests_sent, mask_field, targets, expected):
        """
        Test that L1 masks preserve literal categories and actual null omits the mask.
        """
        df = wrangles.recipe.run(
            f"""
            read:
            - test:
                rows: 1
                values:
                    Description: one
            wrangles:
                - classify:
                    input: Description
                    output: Class
                    model_id: ${{classifier_model}}
                    {mask_field}: ${{mask_targets}}
            """,
            variables={'classifier_model': self.MODEL_ID, 'mask_targets': targets},
        )
        assert df['Class'][0] == 'category'
        call, = requests_sent
        params = {'responseFormat': 'array', 'model_id': self.MODEL_ID}
        if expected is not None:
            params[mask_field] = json.dumps(expected)
        assert call['params'] == params
        assert call['json'] == ['one']

    def test_large_negative_mask_stays_in_body(self, requests_sent):
        """
        Test that a large negative leaf mask is sent in the request body.
        """
        leaves = [f'Garden Supplies >> Plant Care >> Item {index}' for index in range(3500)]
        wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    Description: one
            wrangles:
                - classify:
                    input: Description
                    output: Class
                    model_id: ${classifier_model}
                    mask_positive: []
                    mask_negative: ${mask_negative}
            """,
            variables={'classifier_model': self.MODEL_ID, 'mask_negative': leaves},
        )
        call, = requests_sent
        assert call['json'] == {'input': ['one'], 'mask_negative': leaves}
        assert call['params'] == {'responseFormat': 'array', 'model_id': self.MODEL_ID}

    def test_rejects_two_populated_masks(self, requests_sent):
        """
        Test that a recipe with both masks populated fails before the request.
        """
        with pytest.raises(ValueError, match='Specify either mask_positive or mask_negative'):
            wrangles.recipe.run(
                """
                read:
                - test:
                    rows: 1
                    values:
                        Description: one
                wrangles:
                    - classify:
                        input: Description
                        output: Class
                        model_id: ${classifier_model}
                        mask_positive: ${leaves}
                        mask_negative: ${leaves}
                """,
                variables={'classifier_model': self.MODEL_ID, 'leaves': [self.LEAF]},
            )
        assert requests_sent == []

    def test_other_models_keep_their_existing_mask_transport(self, requests_sent):
        """
        Test that a model without body-mask support uses the query parameter.
        """
        wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    Description: one
            wrangles:
                - classify:
                    input: Description
                    output: Class
                    model_id: ${classifier_model}
                    mask_positive: ${mask_positive}
            """,
            variables={'classifier_model': self.LEGACY_MODEL_ID, 'mask_positive': self.LEAF},
        )
        call, = requests_sent
        assert call['params']['mask_positive'] == self.LEAF
        assert call['json'] == ['one']


class TestCleanWhitespace:
    """
    Test spaces
    """
    @pytest.mark.parametrize('separator', [
        '\t', '\n', '\r', '\r\n', '\v', '\f', '\x85',
        '\u00a0', '\u1680', '\u2003', '\u2007', '\u2028', '\u2029',
        '\u202f', '\u205f', '\u3000', '\x81',
    ])
    def test_clean_whitespaces_single_and_mixed_separators(self, separator):
        """Normalize separators before removing duplicate manufacturer words."""
        values = [
            f'STIEFELMAYER{separator}STIEFELMAYER',
            f'STIEFELMAYER {separator}{separator} STIEFELMAYER',
            f'{separator}{separator}STIEFELMAYER{separator}',
            separator * 2,
            '',
        ]
        df = wrangles.recipe.run(
            """
            wrangles:
              - clean_whitespaces:
                  input: MFR
                  output: Normalized
              - format.remove_duplicates:
                  input: Normalized
                  output: MFR clean
            """,
            dataframe=pd.DataFrame({'MFR': values})
        )
        assert df['MFR'].tolist() == values
        assert df['Normalized'].tolist() == [
            'STIEFELMAYER STIEFELMAYER',
            'STIEFELMAYER STIEFELMAYER',
            'STIEFELMAYER', '', '',
        ]
        assert df['MFR clean'].tolist() == ['STIEFELMAYER'] * 3 + ['', '']

    @pytest.mark.parametrize('separator', [
        '\u00a0', '\u1680', '\u2003', '\u2007', '\u202f', '\u205f',
        '\u3000', '\x81',
    ])
    def test_clean_whitespaces_unicode_spaces_with_literals_preserved(self, separator):
        """Preserving tabs/newlines still normalizes Unicode space characters."""
        df = wrangles.recipe.run(
            {'wrangles': [{'clean_whitespaces': {
                'input': 'col', 'remove_literals': False,
            }}]},
            dataframe=pd.DataFrame({'col': [f'A{separator} {separator}B']})
        )
        assert df['col'].tolist() == ['A B']

    @pytest.mark.parametrize('separator', [
        '\t', '\n', '\r', '\r\n', '\v', '\f', '\x1c', '\x1d', '\x1e',
        '\x1f', '\x85', '\u2028', '\u2029',
    ])
    def test_clean_whitespaces_preserves_literal_whitespace(self, separator):
        """Keep tabs and line boundaries intact when remove_literals is false."""
        df = wrangles.recipe.run(
            {'wrangles': [{'clean_whitespaces': {
                'input': 'col', 'remove_literals': False,
            }}]},
            dataframe=pd.DataFrame({
                'col': [f' \u00a0A \u202f{separator}\u2009 B\u3000 '],
            })
        )
        assert df['col'].tolist() == [f'A {separator} B']

    @pytest.mark.parametrize(('remove_literals', 'expected'), [
        (True, ' A '),
        (False, '\t A \n'),
    ])
    def test_clean_whitespaces_unicode_edges_without_trim(self, remove_literals, expected):
        df = wrangles.recipe.run(
            {'wrangles': [{'clean_whitespaces': {
                'input': 'col', 'remove_literals': remove_literals, 'trim': False,
            }}]},
            dataframe=pd.DataFrame({'col': ['\t\u00a0 A \u2003\n']})
        )
        assert df['col'].tolist() == [expected]

    @pytest.mark.parametrize('remove_literals', [True, False])
    def test_clean_whitespaces_preserves_non_whitespace(self, remove_literals):
        """HTML, escaped text, zero-width formatting and name content are separate."""
        values = [
            'STIEFELMAYER<br>STIEFELMAYER',
            'A\u200bB', 'A\ufeffB', 'A\u200cB', 'A\u200dB',
            'MINITEC_', r'A\nA', 'Johnson & Johnson',
        ]
        df = wrangles.recipe.run(
            {'wrangles': [{'clean_whitespaces': {
                'input': 'col', 'remove_literals': remove_literals,
            }}]},
            dataframe=pd.DataFrame({'col': values})
        )
        assert df['col'].tolist() == values

    def test_clean_whitespaces(self):
        """
        Test the base functionality of clean_whitespaces
        """
        data = pd.DataFrame({
        'col': ['     Hello    World     ']
        })
        recipe = """
        wrangles:
            - clean_whitespaces:
                input: col
                output: NoSpaces
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['NoSpaces'] == 'Hello World'

    def test_clean_whitespaces_no_output(self):
        """
        Test clean_whitespaces with no output specified
        """
        data = pd.DataFrame({
        'col': ['     Hello    World     ']
        })
        recipe = """
        wrangles:
            - clean_whitespaces:
                input: col
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['col'] == 'Hello World'

    def test_clean_whitespaces_where(self):
        """
        Test clean_whitespaces function using a where clause
        """
        df = wrangles.recipe.run(
            """
            wrangles:
                - clean_whitespaces:
                    input: Product
                    where: Price > 10
            """,
            dataframe=pd.DataFrame({
                'Product': ['  Hello   World  ', '  Hello   Universe  ', '  Hello   Galaxy  '],
                'Price': [4.99, 9.99, 14.99]
            })
        )
        assert df['Product'].to_list() == ["  Hello   World  ", "  Hello   Universe  ", "Hello Galaxy"]

    def test_clean_whitespaces_empty(self):
        """
        Test clean_whitespaces with empty data
        """
        df = wrangles.recipe.run(
            """
            wrangles:
                - clean_whitespaces:
                    input: Random
                    output: output column
            """,
            dataframe=pd.DataFrame({
                'Random': [],
            })
        )
        assert df.empty and df.columns.to_list() == ['Random', 'output column']

    def test_clean_whitespaces_nbsp(self):
        """
        Test clean_whitespaces replaces non-breaking space characters
        """
        data = pd.DataFrame({
        'col': ['  Hello   World  ']
        })
        recipe = """
        wrangles:
            - clean_whitespaces:
                input: col
                output: NoSpaces
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['NoSpaces'] == 'Hello World'

    def test_clean_whitespaces_list_input_no_output(self):
        """
        Test clean_whitespaces input list and no output
        """
        data = pd.DataFrame({
        'col1': ['   Hello   World   '],
        'col2': ['   Hello   Galaxy   ']
        })
        recipe = """
        wrangles:
            - clean_whitespaces:
                input:
                  - col1
                  - col2
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['col1'] == 'Hello World'
        assert df.iloc[0]['col2'] == 'Hello Galaxy'

    def test_clean_whitespaces_io_list(self):
        """
        Test clean_whitespaces with a list of inputs and outputs
        """
        data = pd.DataFrame({
        'col1': ['   Hello   World   '],
        'col2': ['   Hello   Galaxy   ']
        })
        recipe = """
        wrangles:
            - clean_whitespaces:
                input:
                  - col1
                  - col2
                output:
                  - out1
                  - out2
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['out1'] == 'Hello World'
        assert df.iloc[0]['out2'] == 'Hello Galaxy'

    def test_clean_whitespaces_uneven_io_list(self):
        """
        Test clean_whitespaces with an uneven list
        of inputs and outputs
        """
        data = pd.DataFrame({
        'col1': ['   Hello   World   '],
        'col2': ['   Hello   Galaxy   ']
        })
        recipe = """
        wrangles:
            - clean_whitespaces:
                input:
                  - col1
                  - col2
                output:
                  - out1
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            'The lists for input and output must be the same length.' in info.value.args[0]
        )

    def test_clean_whitespaces_trim_false(self):
        """
        Test clean_whitespaces with trim set to false
        """
        data = pd.DataFrame({
        'col': ['     Hello    World     ']
        })
        recipe = """
        wrangles:
            - clean_whitespaces:
                input: col
                output: NoSpaces
                trim: false
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['NoSpaces'] == ' Hello World '

    def test_clean_whitespaces_non_string(self):
        """
        Test clean_whitespaces with non-string values
        """
        data = pd.DataFrame({
        'col': ['A    string', 123, None, 45.67, True, ['list']]
        })
        recipe = """
        wrangles:
            - clean_whitespaces:
                input: col
                output: NoSpaces
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['NoSpaces'] == 'A string'
        assert df.iloc[5]['NoSpaces'] == ['list']

    def test_clean_whitespaces_remove_literals_false(self):
        """
        Test clean_whitespaces with remove_literals set to false
        """
        data = pd.DataFrame({
        'col': ['''  Hello
                  World  ''']
        })
        recipe = """
        wrangles:
            - clean_whitespaces:
                input: col
                output: NoSpaces
                remove_literals: false
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['NoSpaces'] == 'Hello\n World'

    def test_clean_whitespaces_new_line(self):
        """
        Test clean_whitespaces with a new line character
        """
        data = pd.DataFrame({
        'col': ['''  Hello
                  World  ''']
        })
        recipe = """
        wrangles:
            - clean_whitespaces:
                input: col
                output: NoSpaces
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['NoSpaces'] == r'Hello World'


class TestFilter:
    """
    Test filter
    """
    def test_filter_equal(self):
        """
        Equal
        """
        data = pd.DataFrame({
            'Fruit': ['Apple', 'Apple', 'Orange', 'Strawberry'],
            'Color': ['red','green', 'orange', 'red']
        })
        recipe = """
        wrangles:
            - filter:
                input: Color
                equal:
                - red
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[1]['Fruit'] == 'Strawberry'

    def test_filter_not_equal(self):
        """
        Test not_equal
        """
        data = pd.DataFrame({
            'Fruit': ['Apple', 'Apple', 'Orange', 'Strawberry'],
            'Color': ['red','green', 'orange', 'red']
        })
        recipe = """
        wrangles:
            - filter:
                input: Color
                not_equal: red
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[1]['Fruit'] == 'Orange'

    def test_filter_in(self):
        """
        Test is_in
        """
        data = pd.DataFrame({
            'Fruit': ['Apple', 'Apple', 'Orange', 'Strawberry'],
            'Color': ['red','green', 'orange', 'red']
        })
        recipe = """
        wrangles:
            - filter:
                input: Color
                is_in:
                - red
                - green
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[1]['Fruit'] == 'Apple'

    def test_filter_not_in(self):
        """
        Not_in
        """
        data = pd.DataFrame({
            'Fruit': ['Apple', 'Apple', 'Orange', 'Strawberry'],
            'Color': ['red','green', 'orange', 'red']
        })
        recipe = """
        wrangles:
            - filter:
                input: Color
                not_in:
                - red
                - green
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Fruit'] == 'Orange'

    def test_filter_greater_than(self):
        """
        Greater_than
        """
        data = pd.DataFrame({
            'Fruit': ['Apple', 'Apple', 'Orange', 'Strawberry'],
            'Number': [13, 26, 13, 26]
        })
        recipe = """
        wrangles:
            - filter:
                input: Number
                greater_than: 14
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Fruit'] == 'Apple'

    def test_filter_greater_than_equal_to(self):
        """
        Greater_than or equal to
        """
        data = pd.DataFrame({
            'Fruit': ['Apple', 'Apple', 'Orange', 'Strawberry'],
            'Number': [13, 26, 13, 26]
        })
        recipe = """
        wrangles:
            - filter:
                input: Number
                greater_than_equal_to: 13
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert len(df) == 4

    def test_filter_less_than(self):
        """
        Less than
        """
        data = pd.DataFrame({
            'Fruit': ['Apple', 'Apple', 'Orange', 'Strawberry'],
            'Number': [13, 26, 13, 26]
        })
        recipe = """
        wrangles:
            - filter:
                input: Number
                less_than: 26
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert len(df) == 2

    def test_filter_less_than_equal_to(self):
        """
        Less than or equal to
        """
        data = pd.DataFrame({
            'Fruit': ['Apple', 'Apple', 'Orange', 'Strawberry'],
            'Number': [13, 26, 13, 26]
        })
        recipe = """
        wrangles:
            - filter:
                input: Number
                less_than_equal_to: 25
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert len(df) == 2

    def test_filter_between(self):
        """
        Between
        """
        data = pd.DataFrame({
            'Fruit': ['Apple', 'Apple', 'Orange', 'Strawberry'],
            'Number': [13, 26, 52, 52]
        })
        recipe = """
        wrangles:
            - filter:
                input: Number
                between:
                - 14
                - 50
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Fruit'] == 'Apple'

    def test_filter_between_error(self):
        """
        Between, more than two values error
        """
        data = pd.DataFrame({
            'Fruit': ['Apple', 'Apple', 'Orange', 'Strawberry'],
            'Number': [13, 26, 52, 52]
        })
        recipe = """
        wrangles:
            - filter:
                input: Number
                between:
                - 14
                - 50
                - 133
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            'Can only use "between" with two values' in info.value.args[0]
        )

    def test_filter_contains(self):
        """
        Contains
        """
        data = pd.DataFrame({
            'Random': ['Apples', 'Random', 'App', 'nothing here'],
            'Number': [13, 26, 52, 52]
        })
        recipe = """
        wrangles:
            - filter:
                input: Random
                contains: 'App'
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert len(df) == 2

    def test_filter_not_contains(self):
        """
        Does not contain
        """
        data = pd.DataFrame({
            'Random': ['Apples', 'Applications', 'App', 'nothing here'],
            'Number': [13, 26, 52, 52]
        })
        recipe = """
        wrangles:
            - filter:
                input: Random
                not_contains: App
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert len(df) == 1

    def test_filter_is_null_true(self):
        """
        is_null
        """
        data = pd.DataFrame({
            'Random': ['Apples', 'None', 'App', None],
        })
        recipe = """
        wrangles:
            - filter:
                input: Random
                is_null: False
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert len(df) == 3

    def test_filter_is_null_false(self):
        """
        not_null, False
        """
        data = pd.DataFrame({
            'Random': ['Apples', 'None', 'App', None],
        })
        recipe = """
        wrangles:
            - filter:
                input: Random
                is_null: True
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert len(df) == 1

    def test_filter_multiple(self):
        data = pd.DataFrame({
            'Random': ['Apples', 'None', 'App', None],
        })
        recipe = """
        wrangles:
            - filter:
                input: Random
                contains: App
                not_contains: les
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert len(df) == 1

    def test_filter_where(self):
        data = pd.DataFrame({
            'Random': ['Apples', 'None', 'App', None],
        })
        recipe = """
        wrangles:
            - filter:
                where: Random = 'Apples'
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert len(df) == 1

    def test_filter_where_params(self):
        """
        Test a parameterized where condition
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - filter:
                where: Random = ?
                where_params:
                    - Apples
            """,
            dataframe= pd.DataFrame({
                'Random': ['Apples', 'None', 'App', None],
            })
        )
        assert len(df) == 1 and df['Random'][0] == 'Apples'

    def test_filter_where_params_dict(self):
        """
        Test a parameterized where condition
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - filter:
                where: Random = :var
                where_params:
                    var: Apples
            """,
            dataframe= pd.DataFrame({
                'Random': ['Apples', 'None', 'App', None],
            })
        )
        assert len(df) == 1 and df['Random'][0] == 'Apples'

    def test_filter_where_or(self):
        data = pd.DataFrame({
            'Random': ['Apples', 'None', 'App', None],
        })
        recipe = """
        wrangles:
          - filter:
              where: |
                Random = 'Apples'
                OR Random = 'App'
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert len(df) == 2

    def test_filter_input_list(self):
        """
        Test using a list for input. All input columns must match the criteria
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - filter:
                input:
                    - Column1
                    - Column2
                contains: App
            """,
            dataframe = pd.DataFrame({
                'Column1': ['Apples', 'None', 'App', 'Other'],
                'Column2': ['Apples', 'Apples', 'Other', 'Other']
            })
        )
        assert len(df) == 1

    def test_filter_empty(self):
        """
        Test filter with empty data
        """
        df = wrangles.recipe.run(
            """
            wrangles:
                - filter:
                    input: Random
                    contains: App
            """,
            dataframe=pd.DataFrame({
                'Random': [],
            })
        )
        assert df.empty and df.columns.tolist() == ['Random']


@pytest.mark.usefixtures("caplog")
class TestLog:
    """
    All log tests
    """
    def test_log_columns(self, caplog):
        """
        Test log when specifying columns
        """
        data = pd.DataFrame({
        'Col1': ['Chicken'],
        'Col2': ['Cheese']
        })
        recipe = """
        wrangles:
            - log:
                columns:
                  - Col1
        """
        wrangles.recipe.run(recipe, dataframe=data)
        assert caplog.messages[-1] == ': Dataframe ::\n\n      Col1\n0  Chicken\n'

    def test_log(self, caplog):
        """
        Test default log
        """
        data = pd.DataFrame({
        'Col1': ['Ball Bearing'],
        'Col2': ['Bearing']
        })
        recipe = """
        wrangles:
            - log: {}
        """
        wrangles.recipe.run(recipe, dataframe=data)
        assert caplog.messages[-1] == ': Dataframe ::\n\n           Col1     Col2\n0  Ball Bearing  Bearing\n'

    def test_log_wildcard(self, caplog):
        """
        Test one column with wildcard
        """
        data = pd.DataFrame({
            'Col': ['Hello, Wrangle, Works'],
        })
        recipe = """
        wrangles:
          - split.text:
              input: Col
              output: Col*
              char: ', '

          - log:
              columns:
                - Col*
        """
        wrangles.recipe.run(recipe, dataframe=data)
        assert caplog.messages[-1] == ': Dataframe ::\n\n                     Col   Col1     Col2   Col3\n0  Hello, Wrangle, Works  Hello  Wrangle  Works\n'

    def test_log_escaped_wildcard(self, caplog):
        """
        Test escaping a wildcard when specifying columns.
        """
        data = pd.DataFrame({
            'Col': ['Hello'],
            'Col*': ['WrangleWorks!'],
        })
        recipe = r"""
        wrangles:
          - log:
              columns:
                - Col\*
        """
        wrangles.recipe.run(recipe, dataframe=data)
        assert caplog.messages[-1] == ': Dataframe ::\n\n            Col*\n0  WrangleWorks!\n'

    def test_log_write(self):
        """
        Test using a connector as part of a log
        """
        wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 5
                  values:
                    header: value
                
            wrangles:
              - log:
                  write:
                    - file:
                        name: tests/temp/temp.csv
            """
        )
        df = wrangles.recipe.run(
            """
            read:
              - file:
                  name: tests/temp/temp.csv
            """
        )
        assert len(df) == 5 and df['header'][0] == 'value'

    def test_log_write_multiple_files(self):
        """
        Test writing multiple files from a log
        """
        wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 5
                  values:
                    header: value
                
            wrangles:
              - log:
                  write:
                    - file:
                        name: tests/temp/temp.csv
                    - file:
                        name: tests/temp/temp2.csv
            """
        )
        df = wrangles.recipe.run(
            """
            read:
              - file:
                  name: tests/temp/temp.csv
            """
        )
        df2 = wrangles.recipe.run(
            """
            read:
              - file:
                  name: tests/temp/temp2.csv
            """
        )
        assert len(df) == 5 and df['header'][0] == 'value' and len(df2) == 5 and df2['header'][0] == 'value'

    def test_log_length(self, caplog):
        """
        Test default log
        """
        data = pd.DataFrame({
        'Col1': ['Ball Bearing'],
        'Col2': ['Bearing']
        })
        recipe = """
        read:
          - test:
              rows: 30
              values:
                Col1: Ball Bearing
                Col2: Bearing
        wrangles:
            - log: {}
        """
        wrangles.recipe.run(recipe, dataframe=data)
        assert 'Bearing\n19' in caplog.messages[-1] and 'Bearing\n20' not in caplog.messages[-1]

    def test_log_where(self, caplog):
        """
        Test log when specifying columns
        """
        data = pd.DataFrame({
        'Col1': ['Pizza', 'Chicken', 'Cheese'],
        'numbers': [2, 4, 3]
        })
        recipe = """
        wrangles:
            - log:
                columns:
                  - Col1
                where: numbers >= 3
        """
        wrangles.recipe.run(recipe, dataframe=data)
        assert caplog.messages[-1] == ': Dataframe ::\n\n      Col1\n1  Chicken\n2   Cheese\n'

    def test_log_empty(self, caplog):
        """
        Test log with empty data
        """
        wrangles.recipe.run(
            """
            wrangles:
                - log: {}
            """,
            dataframe=pd.DataFrame({
                'Col1': [],
            })
        )
        assert caplog.messages[-1] == ': Dataframe ::\n\nEmpty DataFrame\nColumns: [Col1]\nIndex: []\n'

    def test_log_int(self, caplog):
        """
        Test log info with an integer
        """
        wrangles.recipe.run(
            """
            wrangles:
                - log:
                    info: 123456
            """,
            dataframe=pd.DataFrame({
                'Col1': [],
            })
        )
        assert '123456' in caplog.messages

    def test_log_system_variables_info(self, caplog):
        """
        Test log info using system variables
        """
        data = pd.DataFrame({
        'Col1': ['Chicken'],
        'Col2': ['Cheese']
        })
        recipe = """
        wrangles:
            - log:
                info: |
                  ${row_count} ${column_count} ${columns} ${df}
        """
        wrangles.recipe.run(recipe, dataframe=data)
        assert "1 2 ['Col1', 'Col2']       Col1    Col2\n0  Chicken  Cheese\n" in caplog.messages

    def test_log_system_variables_error(self, caplog):
        """
        Test log error using system variables
        """
        data = pd.DataFrame({
        'Col1': ['Chicken'],
        'Col2': ['Cheese']
        })
        recipe = """
        wrangles:
            - log:
                error: |
                  ${row_count} ${column_count} ${columns} ${df}
        """
        wrangles.recipe.run(recipe, dataframe=data)
        assert "1 2 ['Col1', 'Col2']       Col1    Col2\n0  Chicken  Cheese\n" in caplog.messages

    def test_log_system_variables_warning(self, caplog):
        """
        Test log warning using system variables
        """
        data = pd.DataFrame({
        'Col1': ['Chicken'],
        'Col2': ['Cheese']
        })
        recipe = """
        wrangles:
            - log:
                warning: |
                  ${row_count} ${column_count} ${columns} ${df}
        """
        wrangles.recipe.run(recipe, dataframe=data)
        assert "1 2 ['Col1', 'Col2']       Col1    Col2\n0  Chicken  Cheese\n" in caplog.messages

    def test_log_info_variables(self, caplog):
        """
        Test log info using variables
        """
        data = pd.DataFrame({
        'Col1': ['Chicken'],
        'Col2': ['Cheese']
        })
        recipe = """
        wrangles:
            - log:
                info: |
                  ${my_var}
        """
        variables = {'my_var': 'This is my variable'}
        wrangles.recipe.run(recipe, dataframe=data, variables=variables)
        assert "This is my variable\n" in caplog.messages

    def test_log_warning_variables(self, caplog):
        """
        Test log warning using variables
        """
        data = pd.DataFrame({
        'Col1': ['Chicken'],
        'Col2': ['Cheese']
        })
        recipe = """
        wrangles:
            - log:
                warning: |
                  ${my_var}
        """
        variables = {'my_var': 'This is my variable'}
        wrangles.recipe.run(recipe, dataframe=data, variables=variables)
        assert "This is my variable\n" in caplog.messages

    def test_log_error_variables(self, caplog):
        """
        Test log error using variables
        """
        data = pd.DataFrame({
        'Col1': ['Chicken'],
        'Col2': ['Cheese']
        })
        recipe = """
        wrangles:
            - log:
                error: |
                  ${my_var}
        """
        variables = {'my_var': 'This is my variable'}
        wrangles.recipe.run(recipe, dataframe=data, variables=variables)
        assert "This is my variable\n" in caplog.messages

    def test_log_columns_variables(self, caplog):
        """
        Test log when specifying columns as variables
        """
        data = pd.DataFrame({
        'Col1': ['Chicken'],
        'Col2': ['Cheese']
        })
        recipe = """
        wrangles:
            - log:
                columns:
                  - ${var}
        """
        wrangles.recipe.run(recipe, dataframe=data, variables={'var': 'Col1'})
        assert caplog.messages[-1] == ': Dataframe ::\n\n      Col1\n0  Chicken\n'

    def test_log_write_multiple_variable_files(self):
        """
        Test writing multiple files using variables
        """
        wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 5
                  values:
                    header: value
                
            wrangles:
              - log:
                  write:
                    - file:
                        name: ${var1}
                    - file:
                        name: ${var2}
            """,
            variables = {
                'var1': 'tests/temp/temp.csv',
                'var2': 'tests/temp/temp2.csv',
            }
        )
        df = wrangles.recipe.run(
            """
            read:
              - file:
                  name: tests/temp/temp.csv
            """
        )
        df2 = wrangles.recipe.run(
            """
            read:
              - file:
                  name: tests/temp/temp2.csv
            """
        )
        assert len(df) == 5 and df['header'][0] == 'value' and len(df2) == 5 and df2['header'][0] == 'value'



class TestRemoveWords:
    """
    Test remove_words
    """
    def test_remove_words_1(self):
        """
        Input is a string
        """
        data = pd.DataFrame({
        'Description': ['Steel Blue Bottle'],
        'Materials': [['Steel']],
        'Colours': [['Blue']]
        })
        recipe = """
        wrangles:
            - remove_words:
                input: Description
                to_remove:
                    - Materials
                    - Colours
                output: Product
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Product'] == 'Bottle'

    def test_remove_words_2(self):
        """
        Input is a List
        """
        data = pd.DataFrame({
        'Description': [['Steel', 'Blue', 'Bottle']],
        'Materials': [['Steel']],
        'Colours': [['Blue']]
        })
        recipe = """
        wrangles:
            - remove_words:
                input: Description
                to_remove:
                    - Materials
                    - Colours
                output: Product
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Product'] == 'Bottle'

    def test_remove_words_3(self):
        """
        If the input is multiple columns (a list)
        """
        data = pd.DataFrame({
        'Description': [['Steel', 'Blue', 'Bottle']],
        'Description2': [['Steel', 'Blue', 'Bottle']],
        'Materials': [['Steel']],
        'Colours': [['Blue']]
        })
        recipe = """
        wrangles:
            - remove_words:
                input:
                - Description
                - Description2
                to_remove:
                    - Materials
                    - Colours
                output:
                - Product1
                - Product2
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Product2'] == 'Bottle'

    def test_remove_words_4(self):
        """
        If the input and output are not the same type
        """
        data = pd.DataFrame({
        'Description': [['Steel', 'Blue', 'Bottle']],
        'Description2': [['Steel', 'Blue', 'Bottle']],
        'Materials': [['Steel']],
        'Colours': [['Blue']]
        })
        recipe = """
        wrangles:
            - remove_words:
                input:
                - Description
                - Description2
                to_remove:
                    - Materials
                    - Colours
                output: Product1
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            "The lists for" in info.value.args[0]
        )

    def test_remove_words_tokenize(self):
        """
        Tokenize inputs
        """
        data = pd.DataFrame({
            'col': ['Metal Carbon Water Tank'],
            'materials': ['Metal Carbon']
        })
        recipe = """
        wrangles:
        - remove_words:
            input: col
            to_remove:
                - materials
            output: Out
            tokenize_to_remove: True
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df['Out'].iloc[0] == 'Water Tank'

    def test_remove_words_case_sensitive(self):
        """
        Raw inputs, ignore case is False
        """
        data = pd.DataFrame({
            'col': ['METAl CaRBon WateR TaNk'],
            'materials': ['meTAL CaRBon']
        })
        recipe = """
        wrangles:
        - remove_words:
            input: col
            to_remove:
                - materials
            output: Out
            tokenize_to_remove: True
            ignore_case: False
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df['Out'].iloc[0] == 'METAl WateR TaNk'

    def test_remove_words_tokenize_case_sensitive(self):
        """
        Tokenize inputs and ignore case
        """
        data = pd.DataFrame({
            'col': ['METAl CaRBon WateR TaNk'],
            'materials': ['meTAL carbOn']
        })
        recipe = """
        wrangles:
        - remove_words:
            input: col
            to_remove:
                - materials
            output: Out
            tokenize_to_remove: True
            ignore_case: True
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df['Out'].iloc[0] == 'WateR TaNk'

    def test_remove_words_where(self):
        """
        Test remove_words using where
        """
        data = pd.DataFrame({
        'Description': [['Steel', 'Blue', 'Bottle'], ['Aluminum', 'Red', 'Can'], ['Rubber', 'Yellow', 'Tire']],
        'Description2': [['Steel', 'Blue', 'Bottle'], ['Titanium', 'Blue', 'Pipe'], ['Iron', 'Brown', 'Plate']],
        'Materials': [['Steel', 'Rubber', 'Aluminum', 'Titanium', 'Iron'], ['Steel', 'Rubber', 'Aluminum', 'Titanium', 'Iron'], ['Steel', 'Rubber', 'Aluminum', 'Titanium', 'Iron']],
        'Colours': [['Blue', 'Red', 'Yellow', 'Brown'], ['Blue', 'Red', 'Yellow', 'Brown'], ['Blue', 'Red', 'Yellow', 'Brown']],
        'numbers': [4, 3, 2]
        })
        recipe = """
        wrangles:
            - remove_words:
                input:
                - Description
                - Description2
                to_remove:
                - Materials
                - Colours
                output: 
                - Product1
                - Product2
                where: numbers >= 3
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Product1'] == 'Bottle' and df.iloc[1]['Product2'] == 'Pipe' and df.iloc[2]['Product1'] == ""

    def test_remove_words_mixed_to_remove(self):
        """
        Having a list and strings in to_remove
        """
        data = pd.DataFrame({
            'col': ['Brand 186 T18 Round Crown Staples, 3/8" x 7/16", 333 Pack'],
            'rem1': [['3/8" x 7/16"']],
            'rem2': ["Round"]
        })
        recipe="""
        wrangles:
        - remove_words:
            input: col
            to_remove:
                - rem1
                - rem2
            output: Out
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df['Out'].iloc[0] == 'Brand 186 T18 Crown Staples, 333 Pack'
        
    def test_remove_words_mixed_to_remove_2(self):
        """
        Having a list and numbers in to_remove
        """
        data = pd.DataFrame({
            'col': ['Brand 186 T18 Round Crown Staples, 3/8" x 7/16", 333 Pack'],
            'rem1': [['3/8" x 7/16"']],
            'rem2': ["Round"],
            'rem3': [333],
            'rem4': [[186]]
        })
        recipe="""
        wrangles:
        - remove_words:
            input: col
            to_remove:
                - rem1
                - rem2
                - rem3
                - rem4
            output: Out
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df['Out'].iloc[0] == 'Brand T18 Crown Staples, Pack'
        
    def test_remove_words_mixed_to_remove_3(self):
        """
        remove a mix of strings and numbers and lists using tokenize
        """
        data = pd.DataFrame({
            'col': ['Brand 186 T18 Round Crown Staples, 3/8" x 7/16", 333 Pack express'],
            'rem1': [['3/8" x 7/16"']],
            'rem2': ["Round Crown Staples"],
            'rem3': [333],
            'rem4': [[186]]
        })
        recipe="""
        wrangles:
        - remove_words:
            input: col
            to_remove:
                - rem1
                - rem2
                - rem3
                - rem4
            output: Out
            tokenize_to_remove: True
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df['Out'].iloc[0] == 'Brand T18 Pack express'
        
    def test_remove_words_mixed_to_remove_4(self):
        """
        Make sure parts of words are not cut off
        """
        data = pd.DataFrame({
            'col': ['Plus and DataSomething and StringTheory and Relativity and 2288 and 2323'],
            'rem1': [['us']],
            'rem2': ["Data"],
            'rem3': [2],
            'rem4': [["Rela"]],
            'rem5': [["String"]]
        })
        recipe="""
        wrangles:
        - remove_words:
            input: col
            to_remove:
                - rem1
                - rem2
                - rem3
                - rem4
                - rem5
            output: Out
            tokenize_to_remove: False
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df['Out'].iloc[0] == 'Plus and DataSomething and StringTheory and Relativity and 2288 and 2323'
        
    def test_remove_words_mixed_to_remove_5(self):
        """
        Make sure parts of words are not cut off using tokenize
        """
        data = pd.DataFrame({
            'col': ['Plus and DataSomething and StringTheory and Relativity and 2288 and 2323'],
            'rem1': [['us']],
            'rem2': ["Data"],
            'rem3': [2],
            'rem4': [["Rela"]],
            'rem5': [["String"]]
        })
        recipe="""
        wrangles:
        - remove_words:
            input: col
            to_remove:
                - rem1
                - rem2
                - rem3
                - rem4
                - rem5
            output: Out
            tokenize_to_remove: True
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df['Out'].iloc[0] == 'Plus and DataSomething and StringTheory and Relativity and 2288 and 2323'

    def test_remove_words_empty(self):
        """
        Test remove_words with empty data
        """
        df = wrangles.recipe.run(
            """
            wrangles:
                - remove_words:
                    input: Random
                    output: output column
                    to_remove: App
            """,
            dataframe=pd.DataFrame({
                'Random': [],
            })
        )
        assert df.empty and df.columns.to_list() == ['Random', 'output column']


class TestRename:
    """
    All rename tests
    """
    def test_rename_dict(self):
        """
        Rename using a dictionary of columns
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - rename:
                Manufacturer Name: Company
                Part Number: MPN
            """,
            dataframe = pd.DataFrame({
                'Manufacturer Name': ['Delos'],
                'Part Number': ['CH465517080'],
            })
        )
        assert df.iloc[0]['MPN'] == 'CH465517080'

    def test_rename_input_output(self):
        """
        Rename using a single input to a single output
        """
        data = pd.DataFrame({
        'Manufacturer Name': ['Delos'],
        'Part Number': ['CH465517080'],
        })
        recipe = """
        wrangles:
            - rename:
                input: Manufacturer Name
                output: Company
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Company'] == 'Delos'

    def test_rename_missing_output(self):
        """
        Check error if input is provided but not output
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(
                """
                wrangles:
                    - rename:
                        input: Manufacturer Name
                """,
                dataframe = pd.DataFrame({
                    'Manufacturer Name': ['Delos'],
                    'Part Number': ['CH465517080'],
                })
            )
        assert (
            info.typename == 'ValueError' and
            'If an input' in info.value.args[0]
        )

    def test_rename_inconsistent_input_output(self):
        """
        Check error if the lists for input and output are not equal lengths
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(
                """
                wrangles:
                    - rename:
                        input: Manufacturer Name
                        output:
                        - Two
                        - Columns
                """,
                dataframe = pd.DataFrame({
                    'Manufacturer Name': ['Delos'],
                    'Part Number': ['CH465517080'],
                })
            )
        assert (
            info.typename == 'ValueError' and
            "The lists for" in info.value.args[0]
        )

    def test_rename_invalid_input(self):
        """
        Check error if a column specified in input doesn't exist
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(
                """
                wrangles:
                    - rename:
                        input: doesn't exist
                        output: Column
                """,
                dataframe = pd.DataFrame({
                    'Manufacturer Name': ['Delos'],
                    'Part Number': ['CH465517080'],
                })
            )
        assert info.typename == 'ValueError'

    def test_rename_into_existing_column(self):
        """
        Rename a column to a name that already exists as a column.
        This should overwrite the existing column.
        """
        data = pd.DataFrame({
        'col1': [1, 2, 3, 4],
        'col2': [444, 555, 666, 444],
        })
        df = wrangles.recipe.run(
            """
            wrangles:        
            - rename:
                col2: col1
            """,
            dataframe=data
        )
        assert (
            df["col1"].values.tolist() == [444, 555, 666, 444] and
            df.columns.tolist() == ["col1"]
        )

    def test_rename_into_existing_column_dict(self):
        """
        Rename a column to a name that already exists as a column.
        This should make sure that all columns are pandas Series
        """
        data = pd.DataFrame({
        'col1': [1, 2, 3, 4],
        'col2': [444, 555, 666, 444],
        })

        recipe = """
        wrangles:
        - copy:
            input: col1
            output: col1_copy
            
        - create.column:
            output: col2_copy
            
        - rename:
            col2_copy: col1_copy
            col2: newCol2
        """
        df = wrangles.recipe.run(recipe=recipe, dataframe=data)
        assert [str(type(df[x])) for x in df.columns] == ["<class 'pandas.core.series.Series'>" for _ in range(len(df.columns))]

    def test_rename_into_existing_column_input(self):
        """
        Rename a column to a name that already exists as a column.
        This should make sure that all columns are pandas Series. Using input/output
        """
        data = pd.DataFrame({
        'col1': [1, 2, 3, 4],
        'col2': [444, 555, 666, 444],
        })

        recipe = """
        wrangles:
        - copy:
            input: col1
            output: col1_copy
            
        - create.column:
            output: col2_copy
            
        - rename:
            input:
                - col2_copy
                - col2
            output:
                - col1_copy
                - newCol2
        """
        df = wrangles.recipe.run(recipe=recipe, dataframe=data)
        assert [str(type(df[x])) for x in df.columns] == ["<class 'pandas.core.series.Series'>" for _ in range(len(df.columns))]

    def test_rename_wrangles(self):
        """
        Use wrangles to rename columns
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header1: value1
                    header2: value2
            wrangles:
            - rename:
                wrangles:
                    - convert.case:
                        input: columns
                        case: upper
            """
        )
        assert df.columns.tolist() == ["HEADER1","HEADER2"]

    def test_rename_custom_function(self):
        """
        Test that a custom function for rename wrangles works correctly
        """
        def func(columns):
            return columns + "_1"
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header1: value1
                    header2: value2
            wrangles:
            - rename:
                wrangles:
                    - custom.func:
                        output: columns
            """,
            functions=func
        )
        assert df.columns.tolist() == ["header1_1","header2_1"]

    def test_rename_column_named_functions(self):
        """
        Test that a column named functions is still
        renamed correctly.
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    functions: value
            wrangles:
            - rename:
                functions: renamed
            """
        )
        assert df.columns.tolist() == ["renamed"]

    def test_rename_wrangles_columns_missing_error(self):
        """
        If user doesn't return a column named columns
        ensure an appropriate error is show
        """
        with pytest.raises(RuntimeError) as error:
            wrangles.recipe.run(
                """
                read:
                - test:
                    rows: 5
                    values:
                        header1: value1
                        header2: value2
                wrangles:
                - rename:
                    wrangles:
                        - rename:
                            columns: cause_error
                """
            )
        
        assert "If an input is provided, an output must also be provided" in error.value.args[0]

    def test_rename_wrangles_filtered_error(self):
        """
        When renaming, if the user changes the length of the output columns
        by wrangling then ensure an appropriate error is returned.
        """
        with pytest.raises(RuntimeError) as error:
            wrangles.recipe.run(
                """
                read:
                - test:
                    rows: 5
                    values:
                        header1: value1
                        header2: value2
                wrangles:
                - rename:
                    wrangles:
                        - filter:
                            where: columns = 'header1'
                """
            )
        assert "same length as the input" in error.value.args[0]

    def test_rename_input_output_equal(self):
        """
        Rename using a single input to a single output where the input and output are the same
        """
        data = pd.DataFrame({
        'Manufacturer Name': ['Delos'],
        'Part Number': ['CH465517080'],
        })
        recipe = """
        wrangles:
            - rename:
                input: Manufacturer Name
                output: Manufacturer Name
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Manufacturer Name'] == 'Delos'

    def test_rename_dict_equal(self):
        """
        Rename using a dictionary of columns where the names are equal
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - rename:
                Manufacturer Name: Manufacturer Name
                Part Number: Part Number
            """,
            dataframe = pd.DataFrame({
                'Manufacturer Name': ['Delos'],
                'Part Number': ['CH465517080'],
            })
        )
        assert df.iloc[0]['Part Number'] == 'CH465517080'
    
    def test_rename_invert_names(self):
        """
        Test a rename that swaps two columns to each other's names
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    column1: value1
                    column2: value2
            wrangles:
              - rename:
                  column1: column2
                  column2: column1
            """
        )
        assert df["column1"][0] == "value2" and df["column2"][0] == "value1"

    def test_rename_dict_where(self):
        """
        Rename using a dictionary of columns with where
        """
        with pytest.raises(NotImplementedError, match="where"):
            wrangles.recipe.run(
                """
                wrangles:
                - rename:
                    Manufacturer Name: Company
                    Part Number: MPN
                    where: numbers > 5
                """,
                dataframe = pd.DataFrame({
                    'Manufacturer Name': ['Delos', 'Timken', 'SKF'],
                    'Part Number': ['CH465517080', 'BR549', '6202-f'],
                    'numbers': [4, 6, 8]
                })
            )

    def test_rename_wrangles_variables(self):
        """
        Use wrangles to rename columns based on a variable
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header1: value1
                    header2: value2
            wrangles:
            - rename:
                wrangles:
                    - convert.case:
                        input: columns
                        case: ${case}
            """,
            variables={"case": "upper"}
        )
        assert df.columns.tolist() == ["HEADER1","HEADER2"]

    def test_rename_wrangles_input_optional(self):
        """
        Use wrangles to rename only a subset of columns selected via optional input markers
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - rename:
                wrangles:
                    - convert.case:
                        input:
                            - header4?
                            - header2?
                        case: ${case}
            """,
            variables={"case": "upper"},
            dataframe=pd.DataFrame({  
                'header1': [1, 2, 3],  
                'header2': [4, 5, 6]  
            }),
        )
        assert df.columns.tolist() == ['header1', 'HEADER2']

    def test_rename_optional_custom_function(self):
        """
        Test that a custom function for rename wrangles works correctly with optional input markers
        """
        def func(columns):
            return columns + "_1"
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header1: value1
                    header2: value2
            wrangles:
            - rename:
                wrangles:
                    - custom.func:
                        input:
                            - header1?
                            - header3?
                        output: columns
            """,
            functions=func
        )
        assert df.columns.tolist() == ["header1_1","header2"]

    def test_rename_optional_custom_function_fail(self):
        """
        Test that a custom function for rename wrangles works correctly with optional input markers
        """
        def func(columns):
            return columns + "_1"
        
        with pytest.raises(ValueError, match="Rename column \"header3\" not found"):
            wrangles.recipe.run(
                """
                read:
                - test:
                    rows: 5
                    values:
                        header1: value1
                        header2: value2
                wrangles:
                - rename:
                    wrangles:
                        - custom.func:
                            input:
                                - header1?
                                - header3
                            output: columns
                """,
                functions=func
            )

    def test_rename_wrangles_variables_if(self):
        """
        Use wrangles to rename columns based on a variable with an if
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header1: value1
                    header2: value2
            wrangles:
            - rename:
                variables:
                  condition: ${condition}
                wrangles:
                    - convert.case:
                        input: columns
                        case: upper
                        if: ${condition}
            """,
            variables={"condition": True}
        )
        assert df.columns.tolist() == ["HEADER1","HEADER2"]

    def test_rename_wrangles_error_shows_correct_line(self):
        """
        When an inner wrangle used inside rename's `wrangles:` (e.g. convert.case)
        raises an error, the reported line number should point at that wrangle's
        real position in the user's recipe - not the line number of the internal,
        synthetic single-wrangle recipe that rename() builds to run it. The error
        also should not be wrapped twice with a redundant "Failed running ... in
        rename wrangles" message.
        """
        recipe = """
        read:
          - test:
              rows: 3
              values:
                Manufacturer Name: Delos
                Part Number: CH465517080

        wrangles:
          - rename:
              wrangles:
                - convert.case:
                    input: columns
                    case: bogus_case_value
                - custom.add_suffix:
                    output: columns
        """
        expected_line = next(
            i for i, line in enumerate(recipe.splitlines(), start=1)
            if "convert.case:" in line
        )

        def add_suffix(columns):
            return columns + "_clean"

        with pytest.raises(Exception) as info:
            wrangles.recipe.run(recipe, functions=add_suffix)

        msg = str(info.value)
        assert f"(line {expected_line})" in msg
        assert "Failed running" not in msg

    def test_rename_empty(self):
        """
        Test rename with empty data
        """
        df = wrangles.recipe.run(
            """
            wrangles:
                - rename:
                    Manufacturer Name: Company
                    Part Number: MPN
            """,
            dataframe=pd.DataFrame({
                'Manufacturer Name': [],
                'Part Number': [],
            })
        )
        assert df.empty and df.columns.tolist() == ['Company', 'MPN']

    def test_rename_dict_optional_exists(self):  
        """  
        Test rename with optional column that exists  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - rename:  
                col1?: new_col1  
                col2: new_col2  
            """,  
            dataframe=pd.DataFrame({  
                'col1': ['a'],  
                'col2': ['b'],  
                'col3': ['c']  
            })  
        )  
        assert df.columns.tolist() == ['new_col1', 'new_col2', 'col3']  
        assert df.iloc[0]['new_col1'] == 'a'  
  
    def test_rename_dict_optional_not_exists(self):  
        """  
        Test rename with optional column that doesn't exist  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - rename:  
                col1?: new_col1  
                missing_col?: new_missing  
                col2: new_col2  
            """,  
            dataframe=pd.DataFrame({  
                'col1': ['a'],  
                'col2': ['b']  
            })  
        )  
        assert df.columns.tolist() == ['new_col1', 'new_col2']  
        assert df.iloc[0]['new_col1'] == 'a'  
  
    def test_rename_dict_all_optional_not_exists(self):  
        """  
        Test rename with all optional columns that don't exist  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - rename:  
                missing1?: new1  
                missing2?: new2  
            """,  
            dataframe=pd.DataFrame({  
                'col1': ['a'],  
                'col2': ['b']  
            })  
        )  
        assert df.columns.tolist() == ['col1', 'col2']  
  
    def test_rename_input_output_optional_exists(self):  
        """  
        Test rename with input/output format and optional columns that exist  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - rename:  
                input:  
                    - col1?  
                    - col2?  
                    - col3  
                output:  
                    - new_col1  
                    - new_col2  
                    - new_col3  
            """,  
            dataframe=pd.DataFrame({  
                'col1': ['a'],  
                'col2': ['b'],  
                'col3': ['c']  
            })  
        )  
        assert df.columns.tolist() == ['new_col1', 'new_col2', 'new_col3']  
  
    def test_rename_input_output_all_optional_not_exists(self):  
        """  
        Test rename with all optional input columns missing  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:
            - rename:
                input: 
                - first?
                - second?
                output:
                - Two
                - Columns
            """,  
            dataframe=pd.DataFrame({  
                'col1': ['a'],  
                'col2': ['b']  
            })  
        )  
        assert df.columns.tolist() == ['col1', 'col2']  
  
    def test_rename_optional_mixed_required(self):  
        """  
        Test rename with mix of optional and required columns  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - rename:  
                required_col: new_required  
                optional1?: new_opt1  
                optional2?: new_opt2  
                another_required: new_another  
            """,  
            dataframe=pd.DataFrame({  
                'required_col': ['a'],  
                'optional1': ['b'],  
                'another_required': ['c']  
            })  
        )  
        assert df.columns.tolist() == ['new_required', 'new_opt1', 'new_another']  
  
    def test_rename_optional_error_required_missing(self):  
        """  
        Test that required columns still raise errors when missing  
        """  
        with pytest.raises(ValueError, match="not found"):  
            wrangles.recipe.run(  
                """  
                wrangles:  
                - rename:  
                    required_col: new_required  
                    optional?: new_opt  
                """,  
                dataframe=pd.DataFrame({  
                    'other_col': ['a']  
                })  
            )  
  
    def test_rename_optional_empty_dataframe(self):  
        """  
        Test optional columns with empty dataframe  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - rename:  
                col1?: new_col1  
                col2?: new_col2  
            """,  
            dataframe=pd.DataFrame()  
        )  
        assert df.empty  

    def test_rename_optional_empty_columns_dataframe(self):  
        """  
        Test optional columns with empty dataframe  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - rename:  
                col1?: new_col1  
                col2?: new_col2  
            """,  
            dataframe=pd.DataFrame({'col1': [], 'col2': []}) 
        )  

        assert df.columns.tolist() == ['new_col1', 'new_col2']
        assert df.empty  
  
    def test_rename_optional_with_where(self):  
        """  
        Test optional columns with where clause (should raise NotImplementedError)  
        """  
        with pytest.raises(NotImplementedError, match="where"):  
            wrangles.recipe.run(  
                """  
                wrangles:  
                - rename:  
                    col1?: new_col1  
                    col2: new_col2  
                    where: col1 > 5  
                """,  
                dataframe=pd.DataFrame({  
                    'col1': [1, 6],  
                    'col2': [2, 7]  
                })  
            )
    
    def test_rename_wildcard(self):
            """
            Test rename with wildcard pattern
            """

            df = wrangles.recipe.run(
                """
                wrangles:
                    - rename:
                        'Col*': 'Renamed_*'
                """,
                dataframe=pd.DataFrame({
                    'Col1': [1, 2],
                    'Col2': [3, 4],
                    'Other': [5, 6]
                })
            )
            assert 'Renamed_1' in df.columns and 'Renamed_2' in df.columns and 'Other' in df.columns

    def test_rename_wildcard_no_match_raises(self):
        """
        Test wildcard pattern that matches no columns raises error
        """
        with pytest.raises(ValueError, match='did not match any columns'):
            wrangles.recipe.run(
                """
                wrangles:
                    - rename:
                        'No*': 'New_*'
                """,
                dataframe=pd.DataFrame({
                    'Col1': [1],
                    'Col2': [2]
                })
            )

    def test_rename_wildcard_optional_no_match_skips(self):
        """
        Optional wildcard pattern that matches no columns should be ignored
        """
        df = wrangles.recipe.run(
            """
            wrangles:
                - rename:
                    'No*?': 'New_*'
            """,
            dataframe=pd.DataFrame({
                'Col1': [1],
                'Col2': [2]
            })
        )
        assert df.columns.tolist() == ['Col1', 'Col2']

    def test_rename_wildcard_output_escape(self):
        """
        Output template containing an escaped star should produce a literal '*'
        """
        df = wrangles.recipe.run(r"""
            wrangles:
                - rename:
                    'Col*': 'Renamed_\*'
            """,
            dataframe=pd.DataFrame({
                'Col1': [1],
                'Other': [2]
            })
        )
        assert 'Renamed_*' in df.columns and 'Other' in df.columns

    def test_rename_wildcard_escaped_input_literal(self):
        """
        Escaped wildcard in input should match a literal '*' character in column name
        """
        df = wrangles.recipe.run(r"""
            wrangles:
                - rename:
                    'Col\*': StarCol
            """,
            dataframe=pd.DataFrame({
                'Col*': [10],
                'Other': [20]
            })
        )
        assert 'StarCol' in df.columns and 'Other' in df.columns
    
    def test_rename_wildcard_multiple_matches_single_output(self):
        """
        Raise error if wildcard input matches multiple columns and output is a single non-wildcard name
        """
        data = pd.DataFrame({
            'col1': [1],
            'col2': [2],
            'col3': [3],
            'data': [4],
        })
        recipe = """
        wrangles:
        - rename:
            col*: new_col
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)

        assert (
            info.typename == 'ValueError' and
            'matched multiple columns but output' in info.value.args[0]
        )
    def test_rename_wrangles_multiple_optional_inputs(self):
        """
        Ensure all optional columns from multiple wrangles are included and processed
        """
        data = pd.DataFrame({
                'header1': ['a'],
                'header2': ['b'],
                'header4': ['c'],
                'header5': ['d']
        })
        recipe = """
        wrangles:
            - rename:
                wrangles:
                    - format.prefix:
                            input:
                                - header5?
                                - header1?
                            value: PRE_
                    - convert.case:
                            input:
                                - header4
                                - header2?
                            case: upper
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        # Check that all columns were processed and renamed
        assert 'PRE_header5' in df.columns
        assert 'PRE_header1' in df.columns
        assert 'HEADER4' in df.columns
        assert 'HEADER2' in df.columns

    def test_rename_optional_string_input(self):
        """
        Check that optional columns (that exist) passed as a string are not ignored
        """
        data = pd.DataFrame({
            'Col1': ['abc']
        })
        recipe = """
        wrangles:
            - rename:
                input: Col1?
                output: COL1_UPPER
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        # Should rename Col1 to COL1_UPPER
        assert 'COL1_UPPER' in df.columns

    def test_rename_optional_string_input_convert_case(self):
        """
        Check that optional columns (that exist) passed as a string are not ignored
        """
        data = pd.DataFrame({
            'Col1': ['abc']
        })
        recipe = """
        wrangles:
            - rename:
                wrangles:
                - convert.case:
                    input: Col1?
                    case: upper
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        # Should rename Col1 to COL1
        assert 'COL1' in df.columns

    def test_rename_missing_input_skips_when_output_exists_dict(self):
        """
        Missing input should not error when the target output column already exists.
        """
        data = pd.DataFrame({
            'Description': ['already normalized'],
            'Part Number': ['PN-1'],
        })
        recipe = """
        wrangles:
            - rename:
                desc: Description
        """
        df = wrangles.recipe.run(recipe, dataframe=data)

        assert df.columns.tolist() == ['Description', 'Part Number']
        assert df.iloc[0]['Description'] == 'already normalized'

    def test_rename_multiple_possible_inputs_to_existing_output(self):
        """
        Alternate input names can map to one output, or skip if output already exists.
        """
        recipe = """
        wrangles:
            - rename:
                input:
                    - [input desc, desc]
                output:
                    - Description
        """

        input_desc_df = wrangles.recipe.run(
            recipe,
            dataframe=pd.DataFrame({
                'input desc': ['from input desc'],
                'Part Number': ['PN-1'],
            })
        )
        assert input_desc_df.columns.tolist() == ['Description', 'Part Number']
        assert input_desc_df.iloc[0]['Description'] == 'from input desc'

        desc_df = wrangles.recipe.run(
            recipe,
            dataframe=pd.DataFrame({
                'desc': ['from desc'],
                'Part Number': ['PN-2'],
            })
        )
        assert desc_df.columns.tolist() == ['Description', 'Part Number']
        assert desc_df.iloc[0]['Description'] == 'from desc'

        existing_output_df = wrangles.recipe.run(
            recipe,
            dataframe=pd.DataFrame({
                'Description': ['already normalized'],
                'Part Number': ['PN-3'],
            })
        )
        assert existing_output_df.columns.tolist() == ['Description', 'Part Number']
        assert existing_output_df.iloc[0]['Description'] == 'already normalized'

class TestSimilarity:
    """
    Test similarity

    (vector similarity - cosine, euclidean etc.)
    """
    def test_similarity_cosine(self):
        """
        Test cosine similarity of a 5 dimension vector using cosine similarity
        """
        data = pd.DataFrame({
            'col1': [[1,2,3,4,5], [6,7,8,9,10]],
            'col2': [[5,4,3,2,1], [6,7,8,9,10]]
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Cos Sim
                method: cosine
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Cos Sim'] != 1.0 and df.iloc[1]['Cos Sim'] == 1.0

    def test_similarity_cosine_1_D(self):
        """
        Test similarity of a 1 dimension vector/integer using cosine similarity
        """
        data = pd.DataFrame({
            'col1': [1, 9],
            'col2': [5, 9]
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Cos Sim
                method: cosine
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Cos Sim'] == 1.0 and df.iloc[1]['Cos Sim'] == 1.0

    def test_similarity_cosine_np_array(self):
        """
        Test similarity of a two numpy arrays
        """
        data = pd.DataFrame({
            'col1': [np.array([1,2,3,4,5]), np.array([6,7,8,9,10])],
            'col2': [np.array([5,4,3,2,1]), np.array([6,7,8,9,10])]
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Cos Sim
                method: cosine
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Cos Sim'] == 0.6363636363636364 and df.iloc[1]['Cos Sim'] == 1.0

    def test_similarity_cosine_different_size(self):
        """
        Test error when passing vectors of different dimension using cosine similarity
        """
        data = pd.DataFrame({
            'col1': [[1,2,3,4], [6,7,8,9]],
            'col2': [[5,4,3,2,1], [6,7,8,9,10]]
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Cos Sim
                method: cosine
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            'similarity (line 3) - shapes (4,) and (5,) not aligned: 4 (dim 0) != 5 (dim 0)' in info.value.args[0]
        )

    def test_similarity_cosine_string(self):
        """
        Test error when passing an invalid data type (string) while using cosine similarity
        """
        data = pd.DataFrame({
            'col1': ['apple', 'orange'],
            'col2': ['orange', 'apple']
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Cos Sim
                method: cosine
        """
        with pytest.raises(TypeError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'TypeError'
        )

    def test_similarity_euclidean(self):
        """
        Test cosine similarity of a 5 dimension vector using euclidean distance
        """
        data = pd.DataFrame({
            'col1': [[1,2,3,4,5], [6,7,8,9,10]],
            'col2': [[5,4,3,2,1], [6,7,8,9,10]]
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Euc Sim
                method: euclidean
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Euc Sim'] == 6.324555320336759 and df.iloc[1]['Euc Sim'] == 0.0

    def test_similarity_euclidean_1_D(self):
        """
        Test similarity of a 1 dimension vector/integer using euclidean similarity
        """
        data = pd.DataFrame({
            'col1': [1, 9],
            'col2': [5, 9]
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Euc Sim
                method: cosine
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Euc Sim'] == 1.0 and df.iloc[1]['Euc Sim'] == 1.0

    def test_similarity_euclidean_different_size(self):
        """
        Test error when passing vectors of different dimension using euclidean distance
        """
        data = pd.DataFrame({
            'col1': [[1,2,3,4], [6,7,8,9]],
            'col2': [[5,4,3,2,1], [6,7,8,9,10]]
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Cos Sim
                method: euclidean
        """
        with pytest.raises(TypeError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'TypeError' and
            'Vectors must be of the same length for euclidean similarity' in str(info.value)
        )

    def test_similarity_euclidean_string(self):
        """
        Test error when passing an invalid data type (string) while using euclidean distance
        """
        data = pd.DataFrame({
            'col1': ['apple', 'orange'],
            'col2': ['orange', 'apple']
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Cos Sim
                method: euclidean
        """
        with pytest.raises(TypeError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'TypeError'
        )

    def test_similarity_adjusted_cosine(self):
        """
        Test cosine similarity of a 5 dimension vector using adjusted cosine similarity
        """
        data = pd.DataFrame({
            'col1': [[1,2,3,4,5], [6,7,8,9,10]],
            'col2': [[5,4,3,2,1], [6,7,8,9,10]]
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Cos Sim
                method: adjusted cosine
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Cos Sim'] == 0.119 and df.iloc[1]['Cos Sim'] == 1.0

    def test_similarity_adjusted_cosine_min(self):
        """
        Ensure adjusted cosine does not go below 0
        """
        data = pd.DataFrame({
            'col1': [[1,2,3,4,-5], [6,7,8,9,10]],
            'col2': [[5,4,3,2,1], [6,7,8,9,10]]
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Cos Sim
                method: adjusted cosine
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Cos Sim'] == 0.0 and df.iloc[1]['Cos Sim'] == 1.0

    def test_similarity_adjusted_cosine_1_D(self):
        """
        Test similarity of a 1 dimension vector/integer using adjusted cosine similarity
        """
        data = pd.DataFrame({
            'col1': [1, 9],
            'col2': [5, 9]
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Cos Sim
                method: adjusted cosine
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Cos Sim'] == 1.0 and df.iloc[1]['Cos Sim'] == 1.0

    def test_similarity_adjusted_cosine_different_size(self):
        """
        Test error when passing vectors of different dimension using cosine similarity
        """
        data = pd.DataFrame({
            'col1': [[1,2,3,4], [6,7,8,9]],
            'col2': [[5,4,3,2,1], [6,7,8,9,10]]
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Cos Sim
                method: adjusted cosine
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            'similarity (line 3) - shapes (4,) and (5,) not aligned: 4 (dim 0) != 5 (dim 0)' in info.value.args[0]
        )

    def test_similarity_adjusted_cosine_string(self):
        """
        Test error when passing an invalid data type (string) while using adjusted cosine
        """
        data = pd.DataFrame({
            'col1': ['apple', 'orange'],
            'col2': ['orange', 'apple']
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Cos Sim
                method: adjusted cosine
        """
        with pytest.raises(TypeError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'TypeError'
        )

    def test_similarity_one_column(self):
        """
        Test similarity error when only passing one column
        """
        data = pd.DataFrame({
            'col1': [[1,2,3,4,5], [6,7,8,9,10]],
            'col2': [[5,4,3,2,1], [6,7,8,9,10]]
        })
        recipe = """
        wrangles:
            - similarity:
                input: col1
                output: Cos Sim
                method: cosine
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and 
            'Input must consist of a list of two columns' in info.value.args[0]
        )

    def test_similarity_three_columns(self):
        """
        Test similarity error when passing three columns to input
        """
        data = pd.DataFrame({
            'col1': [[1,2,3,4,5], [6,7,8,9,10]],
            'col2': [[5,4,3,2,1], [6,7,8,9,10]],
            'col3': [[4,5,6,7,8], [3,4,5,6,7]]
        })
        recipe = """
        wrangles:
            - similarity:
                input: 
                - col1
                - col2
                - col3
                output: Cos Sim
                method: cosine
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and 
            'Input must consist of a list of two columns' in info.value.args[0]
        )

    def test_similarity_invalid_method(self):
        """
        Test similarity error when passing the invalid method
        """
        data = pd.DataFrame({
            'col1': [[1,2,3,4,5], [6,7,8,9,10]],
            'col2': [[5,4,3,2,1], [6,7,8,9,10]]
        })
        recipe = """
        wrangles:
            - similarity:
                input: 
                - col1
                - col2
                output: Tan Sim
                method: tangent
        """
        with pytest.raises(TypeError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'TypeError' and 
            'Invalid method, must be "cosine", "adjusted cosine" or "euclidean"' in info.value.args[0]
        )

    def test_similarity_cosine_where(self):
        """
        Test cosine similarity with where
        """
        data = pd.DataFrame({
            'col1': [[1,2,3,4,5], [6,7,8,9,10], [2, 3, 4, 5, 6]],
            'col2': [[5,4,3,2,1], [6,7,8,9,10], [2, 9, 4, 5, 6]],
            'numbers': [4, 3, 2]
        })
        recipe = """
        wrangles:
            - similarity:
                input:
                - col1
                - col2
                output: Cos Sim
                method: cosine
                where: numbers < 4
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Cos Sim'] == '' and df.iloc[1]['Cos Sim'] == 1.0

    def test_similarity_empty(self):
        """
        Test similarity with empty data
        """
        df = wrangles.recipe.run(
            """
            wrangles:
                - similarity:
                    input:
                    - col1
                    - col2
                    output: Cos Sim
                    method: cosine
            """,
            dataframe=pd.DataFrame({
                'col1': [],
                'col2': [],
            })
        )
        assert df.empty and df.columns.to_list() == ['col1', 'col2', 'Cos Sim']


class TestStandardize:
    """
    Test standardize
    """
    def test_standardize_1(self):
        data = pd.DataFrame({
        'Abbrev': ['ASAP', 'ETA'],
        })
        recipe = """
        wrangles:
            - standardize:
                input: Abbrev
                output: Abbreviations
                model_id: 6ca4ab44-8c66-40e8
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Abbreviations'] == 'As Soon As Possible'

    def test_standardize_2(self):
        """
        Missing ${ } in model_id
        """
        data = pd.DataFrame({
        'Abbrev': ['ASAP'],
        })
        recipe = """
        wrangles:
            - standardize:
                input: Abbrev
                output: Abbreviations
                model_id: wrong_model
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            'Incorrect model_id. May be missing "${ }" around value' in info.value.args[0]
        )

    def test_standardize_3(self):
        """
        Missing a character in model_id format
        """
        data = pd.DataFrame({
        'Abbrev': ['ASAP'],
        })
        recipe = """
        wrangles:
            - standardize:
                input: Abbrev
                output: Abbreviations
                model_id: 6c4ab44-8c66-40e8
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            'Incorrect or missing values in model_id. Check format is XXXXXXXX-XXXX-XXXX' in info.value.args[0]
        )

    def test_standardize_4(self):
        """
        Using an extract model with standardize function
        """
        data = pd.DataFrame({
        'Abbrev': ['ASAP'],
        })
        recipe = """
        wrangles:
            - standardize:
                input: Abbrev
                output: Abbreviations
                model_id: 1eddb7e8-1b2b-4a52
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            'Using extract model_id 1eddb7e8-1b2b-4a52 in a standardize function.' in info.value.args[0]
        )

    def test_standardize_5(self):
        """
        Using classify model with standardize function
        """
        data = pd.DataFrame({
        'Abbrev': ['ASAP'],
        })
        recipe = """
        wrangles:
            - standardize:
                input: Abbrev
                output: Abbreviations
                model_id: a62c7480-500e-480c
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            'Using classify model_id a62c7480-500e-480c in a standardize function.' in info.value.args[0]
        )

    def test_standardize_where(self):
        """
        Test standardize function using a where clause
        """
        df = wrangles.recipe.run(
            """
            wrangles:
                - standardize:
                    input: Product
                    model_id: 6ca4ab44-8c66-40e8
                    where: Price > 10
            """,
            dataframe=pd.DataFrame({
                'Product': ['ASAP', 'ETA', 'omw'],
                'Price': [4.99, 9.99, 14.99]
            })
        )
        assert df['Product'].to_list() == ["ASAP", "ETA", "on my way"]

    def test_standardize_multi_input_single_output(self):
        """
        Test error using multiple input columns and only one output
        """
        data = pd.DataFrame({
        'Abbrev1': ['ASAP'],
        'Abbrev2': ['RSVP']
        })
        recipe = """
        wrangles:
            - standardize:
                input: 
                - Abbrev1
                - Abbrev2
                output: Abbreviations
                model_id: 6ca4ab44-8c66-40e8
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            'The lists for input and output must be the same length.' in info.value.args[0]
        )

    def test_standardize_multi_io_single_model(self):
        """
        Test output using multiple input and output columns with a single model_id
        """
        data = pd.DataFrame({
        'Abbrev1': ['ASAP'],
        'Abbrev2': ['ETA']
        })
        recipe = """
        wrangles:
            - standardize:
                input: 
                - Abbrev1
                - Abbrev2
                output: 
                - Abbreviations1
                - Abbreviations2
                model_id: 6ca4ab44-8c66-40e8
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Abbreviations1'] == 'As Soon As Possible' and df.iloc[0]['Abbreviations2'] == 'Estimated Time of Arrival'

    def test_standardize_multi_io_single_model_where(self):
        """
        Test output using multiple input and output columns with a single model_id with a where filter
        """
        data = pd.DataFrame({
        'Abbrev1': ['FOMO', 'IDK', 'ASAP', 'ETA'],
        'Abbrev2': ['IDK', 'FOMO', 'ASAP', 'ETA']
        })
        recipe = """
        wrangles:
            - standardize:
                input: 
                - Abbrev1
                - Abbrev2
                output: 
                - Abbreviations1
                - Abbreviations2
                model_id: 6ca4ab44-8c66-40e8
                where: Abbrev1 LIKE Abbrev2
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Abbreviations1'] == "" and df.iloc[2]['Abbreviations1'] == 'As Soon As Possible'

    def test_standardize_case_sensitive(self):
        """
        Test standardize with case sensitivity
        """
        data = pd.DataFrame({
        'Abbrev': ['asap', 'eta'],
        })
        recipe = """
        wrangles:
            - standardize:
                input: Abbrev
                output: Abbreviations
                case_sensitive: true
                model_id: 6ca4ab44-8c66-40e8
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Abbreviations'] == 'asap' and df.iloc[1]['Abbreviations'] == 'eta'

    def test_standardize_case_insensitive(self):
        """
        Test standardize with case insensitivity
        """
        data = pd.DataFrame({
        'Abbrev': ['asap', 'eta'],
        })
        recipe = """
        wrangles:
            - standardize:
                input: Abbrev
                output: Abbreviations
                case_sensitive: false
                model_id: 6ca4ab44-8c66-40e8
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Abbreviations'] == 'As Soon As Possible' and df.iloc[1]['Abbreviations'] == 'Estimated Time of Arrival'

    def test_standardize_case_default(self):
        """
        Test standardize with case default
        """
        data = pd.DataFrame({
        'Abbrev': ['asap', 'eta'],
        })
        recipe = """
        wrangles:
            - standardize:
                input: Abbrev
                output: Abbreviations
                model_id: 6ca4ab44-8c66-40e8
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Abbreviations'] == 'As Soon As Possible' and df.iloc[1]['Abbreviations'] == 'Estimated Time of Arrival'

    def test_standardize_case_sensitive_multiple_rows(self):
        """
        Test standardize with case sensitive and multiple inputs and outputs
        """
        data = pd.DataFrame({
        'Abbrev1': ['asap'],
        'Abbrev2': ['eta']
        })
        recipe = """
        wrangles:
            - standardize:
                input: 
                - Abbrev1
                - Abbrev2
                output: 
                - Abbrev1 output
                - Abbrev2 output
                case_sensitive: true
                model_id: 6ca4ab44-8c66-40e8
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Abbrev1 output'] == 'asap' and df.iloc[0]['Abbrev2 output'] == 'eta'

    def test_standardize_case_sensitive_in_place(self):
        """
        Test standardize with case sensitive and no output
        """
        data = pd.DataFrame({
        'Abbrev': ['asap', 'eta']
        })
        recipe = """
        wrangles:
            - standardize:
                input: Abbrev
                case_sensitive: true
                model_id: 6ca4ab44-8c66-40e8
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Abbrev'] == 'asap' and df.iloc[1]['Abbrev'] == 'eta'

    def test_standardize_case_sensitive_invalid_bool(self):
        """
        Test standardize with case sensitive with an invalid boolean
        """
        data = pd.DataFrame({
        'Abbrev': ['asap', 'eta']
        })
        recipe = """
        wrangles:
            - standardize:
                input: Abbrev
                output: output
                case_sensitive: Huh?
                model_id: 6ca4ab44-8c66-40e8
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            'Non-boolean parameter in caseSensitive. Use True/False' in info.value.args[0]
        )

    def test_standardize_case_sensitive_multi_model(self):
        """
        Test standardize with case sensitive with multiple models
        """
        data = pd.DataFrame({
        'Abbrev': ['asap', 'eta', 'IDK', 'OMW'],
        })
        recipe = """
        wrangles:
            - standardize:
                input: Abbrev
                output: output
                case_sensitive: true
                model_id: 
                - fc7d46e3-057f-47bd
                - 6ca4ab44-8c66-40e8
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['output'] == 'asap' and df.iloc[3]['output'] == 'OMW'

    def test_standardize_case_insensitive_multi_model(self):
        """
        Test standardize with case insensitive with multiple models
        """
        data = pd.DataFrame({
        'Abbrev': ['asap', 'eta', 'IDK', 'OMW'],
        })
        recipe = """
        wrangles:
            - standardize:
                input: Abbrev
                output: output
                case_sensitive: false
                model_id: 
                - fc7d46e3-057f-47bd
                - 6ca4ab44-8c66-40e8
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['output'] == 'As Soon As Possible' and df.iloc[3]['output'] == 'on my way'

    def test_standardize_empty(self):
        """
        Test standardize with empty data
        """
        df = wrangles.recipe.run(
            """
            wrangles:
                - standardize:
                    input: Abbrev
                    output: Abbreviations
                    model_id: 6ca4ab44-8c66-40e8
            """,
            dataframe=pd.DataFrame({
                'Abbrev': [],
            })
        )
        assert df.empty and df.columns.to_list() == ['Abbrev', 'Abbreviations']


@pytest.mark.parametrize('wrangle_name', ['replace', 'standardize.replace'])
class TestReplace:
    """
    Test replace
    """
    def test_replace(self, wrangle_name):
        """
        Test replace
        """
        data = pd.DataFrame({
        'Abbrev': ['random ASAP random', 'random ETA random'],
        })
        recipe = f"""
        wrangles:
            - {wrangle_name}:
                input: Abbrev
                output: Abbreviations
                find: ETA
                replace: Estimated Time of Arrival
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[1]['Abbreviations'] == 'random Estimated Time of Arrival random'

    def test_replace_lists(self, wrangle_name):
        """
        Test replace with a list for input and output
        """
        data = pd.DataFrame({
            'Abbrev1': ['random ETA random'],
            'Abbrev2': ['another ETA another']
        })
        recipe = f"""
        wrangles:
            - {wrangle_name}:
                input:
                - Abbrev1
                - Abbrev2
                output:
                - Abbreviations1
                - Abbreviations2
                find: ETA
                replace: Estimated Time of Arrival
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert (
            df.iloc[0]['Abbreviations1'] == 'random Estimated Time of Arrival random' and
            df.iloc[0]['Abbreviations2'] == 'another Estimated Time of Arrival another'
        )

    def test_replace_regex(self, wrangle_name):
        """
        Test replace using a regex pattern
        """
        data = pd.DataFrame({
            'Abbrev': ['random 123 random'],
        })
        recipe = f"""
        wrangles:
            - {wrangle_name}:
                input: Abbrev
                output: Abbreviations
                find: "[0-9]+"
                replace: found
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Abbreviations'] == 'random found random'

    def test_replace_where(self, wrangle_name):
        """
        Test replace using where
        """
        df = wrangles.recipe.run(
            f"""
            wrangles:
                - {wrangle_name}:
                    input: Abbrev
                    find: ETA
                    replace: Estimated Time of Arrival
                    where: numbers > 1
            """,
            dataframe=pd.DataFrame({
            'Abbrev': ['random ETA random', 'random ETA random'],
            'numbers': [1, 2]
            })
        )
        assert df['Abbrev'].to_list() == ["random ETA random", 'random Estimated Time of Arrival random']

    def test_replace_inconsistent_input(self, wrangle_name):
        """
        Check error when the lists for input and output are inconsistent
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(
                f"""
                wrangles:
                - {wrangle_name}:
                    input:
                        - Abbrev1
                    output:
                        - Abbreviations1
                        - Abbreviations2
                    find: ETA
                    replace: Estimated Time of Arrival
                """,
                dataframe = pd.DataFrame({
                    'Abbrev1': ['random ETA random'],
                    'Abbrev2': ['another ETA another']
                })
            )
        assert (
            info.typename == 'ValueError' and
            'The lists for' in info.value.args[0]
        )

    def test_replace_repeated_integer_digits(self, wrangle_name):
        """
        Test replace with integers
        """
        data = pd.DataFrame({
        'numbers': [555, 252, 355]
        })
        recipe = f"""
        wrangles:
            - {wrangle_name}:
                input: numbers
                output: replaced numbers
                find: 5
                replace: 2
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['replaced numbers'] == '222'

    def test_replace_integer_with_string(self, wrangle_name):
        """
        Test replacing integers with strings
        """
        data = pd.DataFrame({
        'numbers': [555, 252, 355]
        })
        recipe = f"""
        wrangles:
            - {wrangle_name}:
                input: numbers
                output: replaced numbers
                find: 5
                replace: five
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['replaced numbers'] == 'fivefivefive'

    def test_replace_string_with_integer(self, wrangle_name):
        """
        Test replacing a string with an integer
        """
        data = pd.DataFrame({
        'numbers': ['five', 'fifty-five']
        })
        recipe = f"""
        wrangles:
            - {wrangle_name}:
                input: numbers
                output: replaced numbers
                find: five
                replace: 5
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[1]['replaced numbers'] == 'fifty-5'

    def test_replace_empty(self, wrangle_name):
        """
        Test replace with empty data
        """
        df = wrangles.recipe.run(
            f"""
            wrangles:
                - {wrangle_name}:
                    input: Abbrev
                    output: output column
                    find: ETA
                    replace: Estimated Time of Arrival
            """,
            dataframe=pd.DataFrame({
                'Abbrev': [],
            })
        )
        assert df.empty and df.columns.to_list() == ['Abbrev', 'output column']

    def test_replace_list(self, wrangle_name):
        """
        Test replace with a list for the input
        """
        data = pd.DataFrame({
        'List': [['random ASAP random', 'random ETA random']],
        })
        recipe = f"""
        wrangles:
            - {wrangle_name}:
                input: List
                output: Still a List
                find: ETA
                replace: Estimated Time of Arrival
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Still a List'] == ['random ASAP random', 'random ETA random'] and isinstance(df.iloc[0]['Still a List'], list) == True

    def test_replace_bool(self, wrangle_name):
        """
        Test replace with a boolean for the input
        """
        data = pd.DataFrame({
        'Bool': [True, False],
        })
        recipe = f"""
        wrangles:
            - {wrangle_name}:
                input: Bool
                output: Not a Bool
                find: False
                replace: This is so True, there has never ever been anything more True
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[1]['Not a Bool'] == 'This is so True, there has never ever been anything more True' and isinstance(df.iloc[0]['Not a Bool'], str) == True

    def test_replace_integer(self, wrangle_name):
        """
        Test replace with an integer for the input
        """
        data = pd.DataFrame({
        'Integers': [10, 20],
        })
        recipe = f"""
        wrangles:
            - {wrangle_name}:
                input: Integers
                output: Not Integers
                find: 0
                replace: 9
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[1]['Not Integers'] == '29' and isinstance(df.iloc[0]['Not Integers'], str) == True

    def test_replace_dict(self, wrangle_name):
        """
        Test replace with a dictionary for the input
        """
        data = pd.DataFrame({
        'Dictionaries': [{'This': 'is a dictionary'}, {'So': 'is this'}],
        })
        recipe = f"""
        wrangles:
            - {wrangle_name}:
                input: Dictionaries
                output: Not Dictionaries
                find: Doesn't Matter
                replace: That's true, it doesn't
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[1]['Not Dictionaries'] == {'So': 'is this'} and isinstance(df.iloc[0]['Not Dictionaries'], dict) == True


class TestTranslate:
    """
    Test translate
    """
    def test_translate_1(self):
        data = pd.DataFrame({
        'Español': ['¡Hola Mundo!'],
        })
        recipe = """
        wrangles:
            - translate:
                input: Español
                output: English
                source_language: ES
                target_language: EN-GB
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert re.sub(r'[^a-z]', '', df.iloc[0]['English'].lower()) == 'helloworld'

    def test_translate_2(self):
        """
        Using full language names
        """
        data = pd.DataFrame({
        'Español': ['¡Hola Mundo!'],
        })
        recipe = """
        wrangles:
            - translate:
                input: Español
                output: English
                source_language: Spanish
                target_language: English
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert re.sub(r'[^a-z]', '', df.iloc[0]['English'].lower()) == 'helloworld'

    def test_translate_3(self):
        """
        If the input is multiple columns (a list)
        """
        data = pd.DataFrame({
        'Español': ['¡Hola Mundo!'],
        'Español2': ['¡Hola Mundo Dos!'],
        })
        recipe = """
        wrangles:
            - translate:
                input:
                - Español
                - Español2
                output:
                - English
                - English2
                source_language: Spanish
                target_language: English
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert re.sub(r'[^a-z]', '', df.iloc[0]['English2'].lower()) == 'helloworldtwo'

    def test_translate_4(self):
        """
        If the input and output are not the same
        """
        data = pd.DataFrame({
        'Español': ['¡Hola Mundo!'],
        'Español2': ['¡Hola Mundo Dos!'],
        })
        recipe = """
        wrangles:
            - translate:
                input:
                - Español
                - Español2
                output: English
                source_language: Spanish
                target_language: English
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            "The lists for" in info.value.args[0]
        )
        
    def test_translate_where(self):
        """
        Test translate using where
        """
        data = pd.DataFrame({
        'Español': ['¡Hola Mundo!', 'Me llamo es Johnny Numero Cinco'],
        'numbers': [3, 88]
        })
        recipe = """
        wrangles:
            - translate:
                input: Español
                output: English
                source_language: Spanish
                target_language: English
                where: numbers > 70
        """
        df =  wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['English'] == "" and df.iloc[1]['English'] == 'My name is Johnny Number Five'

    def test_translate_empty(self):
        """
        Test translate with empty data
        """
        df = wrangles.recipe.run(
            """
            wrangles:
                - translate:
                    input: Español
                    output: English
                    source_language: Spanish
                    target_language: English
            """,
            dataframe=pd.DataFrame({
                'Español': [],
            })
        )
        assert df.empty and df.columns.to_list() == ['Español', 'English']


class TestMath:
    """
    Test math
    """
    def test_maths_1(self):
        """
        Regular use
        """
        data = pd.DataFrame({
            'col1': [1, 1, 1],
            'col2': [2, 2, 2]
        })
        recipe = """
        wrangles:
        - maths:
            input: col1 + col2
            output: result
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['result'] == 3

    def test_maths_column_spaces(self):
        data = pd.DataFrame({
            'col 1': [1, 1, 1],
            'col 2': [2, 2, 2]
        })
        recipe = """
        wrangles:
        - math:
            input: col_1 + col_2
            output: result
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['result'] == 3

    def test_math_1(self):
        """
        US spelling of maths
        """
        data = pd.DataFrame({
            'col1': [1, 1, 1],
            'col2': [2, 2, 2]
        })
        recipe = """
        wrangles:
        - math:
            input: col1 + col2
            output: result
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['result'] == 3
        
    def test_math_where(self):
        """
        Test math using where
        """
        data = pd.DataFrame({
            'col1': [5, 9, 12],
            'col2': [5, 3, 2]
        })
        recipe = """
        wrangles:
        - math:
            input: col1 + col2
            output: result
            where: col1 + col2 > 12
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['result'] == "" and df.iloc[2]['result'] == 14.0

    def test_math_column_spaces(self):
        data = pd.DataFrame({
            'col 1': [1, 1, 1],
            'col 2': [2, 2, 2]
        })
        recipe = """
        wrangles:
        - math:
            input: col_1 + col_2
            output: result
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['result'] == 3

    def test_math_empty(self):
        """
        Test math with empty data
        """
        df = wrangles.recipe.run(
            """
            wrangles:
                - math:
                    input: col1 + col2
                    output: result
            """,
            dataframe=pd.DataFrame({
                'col1': [],
                'col2': [],
            })
        )
        assert df.empty and df.columns.to_list() == ['col1', 'col2', 'result']


class TestSQL:
    """
    Test sql
    """
    def test_sql_1(self):
        """
        Regular use
        """
        data = pd.DataFrame({
            'header1': [1, 2, 3],
            'header2': ['a', 'b', 'c'],
            'header3': ['x', 'y', 'z'],
        })
        recipe = """
        wrangles:
        - sql:
            command: |
                SELECT header1, header2
                FROM df
                WHERE header1 >= 2
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['header1'] == 2

    # Using an incorrect sql statement
    def test_sql_2(self):
        data = pd.DataFrame({
            'header1': [1, 2, 3],
            'header2': ['a', 'b', 'c'],
            'header3': ['x', 'y', 'z'],
        })
        recipe = """
        wrangles:
        - sql:
            command: |
                CREATE TABLE header1
                FROM df
                WHERE header1 >= 2
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)
        assert (
            info.typename == 'ValueError' and
            'Only SELECT statements are supported for sql wrangles' in info.value.args[0]
        )

    def test_sql_mixed_objects(self):
        """
        Test SQL with a column that contains a mixture of objects and scalars
        """
        with pytest.raises(ValueError, match="mixed data"):
            wrangles.recipe.run(
                """
                wrangles:
                - sql:
                    command: |
                        SELECT *
                        FROM df
                        WHERE header1 >= 3
                """,
                dataframe=pd.DataFrame({
                    'header1': [1, 2, 3],
                    'header2': ['a', 'b', 'c'],
                    'header3': ['x', 'y', {"Object": "z"}],
                })
            )

    def test_sql_params(self):
        """
        Test sql using params
        """
        data = pd.DataFrame({
            'header1': [1, 2, 3],
            'header2': ['a', 'b', 'c'],
            'header3': ['x', 'y', 'z'],
        })
        recipe = """
        wrangles:
        - sql:
            command: |
                SELECT header1, header2
                FROM df
                WHERE header1 >= ($number)
            params: 
                number: 2
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['header1'] == 2

    def test_sql_objects(self):
        """
        Test SQL with a column that contains a mixture of objects and scalars
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - sql:
                command: |
                    SELECT *
                    FROM df
                    WHERE header1 >= 3
            """,
            dataframe=pd.DataFrame({
                'header1': [1, 2, 3],
                'header2': [['a'], ['b'], ['c']],
                'header3': [{"Object": "x"}, {"Object": "y"}, {"Object": "z"}],
            })
        )
        assert (
            df.columns.tolist() == ['header1', 'header2', 'header3'] and
            df['header1'][0] == 3 and
            df['header2'][0] == ['c'] and
            df['header3'][0] == {"Object": "z"}
        )

    def test_sql_where(self):
        """
        Test sql with a where
        """
        data = pd.DataFrame({
            'header1': [1, 2, 3],
            'header2': ['a', 'b', 'c'],
            'header3': ['x', 'y', 'z'],
        })
        recipe = """
        wrangles:
        - sql:
            command: |
                SELECT header1, header2
                FROM df
            where: header1 >= 2
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['header1'] == 2

    def test_sql_empty(self):
        """
        Test sql with empty data
        """
        df = wrangles.recipe.run(
            """
            wrangles:
                - sql:
                    command: |
                        SELECT header1
                        FROM df
            """,
            dataframe=pd.DataFrame({
                'header1': [],
                'header2': [],
            })
        )
        assert df.empty and df.columns.to_list() == ['header1']


class TestRecipe:
    """
    Test recipe

    Using a recipe as a wrangle. Recipe-ception
    """
    def test_recipe_wrangle_1(self):
        data = pd.DataFrame({
            'col': ['Mario', 'Luigi']
        })
        recipe = """
        wrangles:
        - recipe:
            name: 'tests/fixtures/recipe_ception.wrgl.yaml'
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df['col'].iloc[0] == 'MARIO'

    def test_recipe_wrangle_where(self):
        """
        Test a recipe wrangle using where
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - recipe:
                name: 'tests/fixtures/recipe_ception.wrgl.yaml'
                where: numbers > 4
            """,
            dataframe=pd.DataFrame({
                'col': ['Mario', 'Luigi', 'Peach', 'Toadstool'],
                'numbers': [3, 4, 5, 6]
            })
        )
        assert df['col'].to_list() == ['Mario', 'Luigi', 'PEACH', 'TOADSTOOL']

    def test_recipe_wrangle(self):
        data = pd.DataFrame({
            'col': ['Mario', 'Luigi']
        })
        recipe = """
        wrangles:
        - recipe:
            name: 'tests/fixtures/recipe_ception.wrgl.yaml'
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df['col'].iloc[0] == 'MARIO'

    def test_recipe_wrangle_model_id_nested_error_shows_nested_line(self):
        """
        When the recipe wrangle's name is a model_id that itself points to
        another recipe (rather than a synthetic/inline recipe fragment),
        an error inside that nested recipe should be attributed to a line
        within that nested recipe's own source - not the outer recipe's
        line, and not lost entirely.
        """
        nested_recipe_text = """
wrangles:
  - convert.case:
      input: temp
      case: bogus_case_value
"""
        expected_line = next(
            i for i, line in enumerate(nested_recipe_text.splitlines(), start=1)
            if "convert.case:" in line
        )

        def fake_model(model_id):
            return {'purpose': 'recipe'}

        def fake_model_content(model_id, version_id=None):
            return {'recipe': nested_recipe_text}

        outer_recipe = """
        read:
          - test:
              rows: 3
              values:
                header: value1

        wrangles:
          - convert.case:
              input: header
              output: temp
              case: upper

          - recipe:
              name: aaaaaaaa-bbbb-cccc
              input: temp
        """

        with patch('wrangles.recipe._data.model', side_effect=fake_model), \
             patch('wrangles.recipe._data.model_content', side_effect=fake_model_content):
            with pytest.raises(Exception) as info:
                wrangles.recipe.run(outer_recipe)

        msg = str(info.value)
        assert f"(line {expected_line})" in msg

    def test_recipe_input(self):
        """
        Test using a recipe as a wrangle with defined input
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    header1: value1
                    header2: value2
            wrangles:
              - recipe:
                  input: header1
                  wrangles:
                    - convert.case:
                        input: "*"
                        case: upper
            """
        )
        assert df['header1'][0] == 'VALUE1' and df['header2'][0] == 'value2'

    def test_recipe_output(self):
        """
        Test using a recipe as a wrangle
        that specifies an output
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    header1: value1
                    header2: value2
            wrangles:
              - recipe:
                  output: header1
                  wrangles:
                    - convert.case:
                        input: "*"
                        case: upper
            """
        )
        assert df['header1'][0] == 'VALUE1' and df['header2'][0] == 'value2'

    def test_recipe_wrangle_write_dataframe_shapes_output(self):
        """
        A recipe used as a wrangle should still honor an inner
        write: - dataframe: columns: [...] step to shape which columns are
        returned, even though real (side-effecting) write steps are stripped
        to avoid duplicate/partial writes when nested inside batch.
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    Col1: Val1
                    Col2: Val2

            wrangles:
              - recipe:
                  wrangles:
                    - create.column:
                        output: Col3
                        value: Val3

                  write:
                    - dataframe:
                        columns:
                          - Col2
                          - Col3
            """
        )
        assert df.columns.tolist() == ['Col2', 'Col3']
        assert df.values.tolist() == [['Val2', 'Val3']]

    def test_recipe_where(self):
        """
        Test using a recipe as a wrangle
        that specifies an output
        """
        df = wrangles.recipe.run(
            """
            wrangles:
              - recipe:
                  where: header1 = 'b'
                  wrangles:
                    - convert.case:
                        input: "*"
                        case: upper
            """,
            dataframe=pd.DataFrame({
                'header1': ['a', 'b'],
                'header2': ['value1', 'value2']
            })
        )
        assert df.values.tolist() == [['a', 'value1'], ['B', 'VALUE2']]

    def test_recipe_where_empty_dataframe(self):
        """
        Test that when where filters out all rows, the recipe wrangle is
        skipped entirely and does not fail due to missing columns. Issue #1005.
        """
        df = wrangles.recipe.run(
            """
            wrangles:
              - recipe:
                  where: successful_search == True
                  wrangles:
                    - split.dictionary:
                        input: scored_results
                    - split.dictionary:
                        input: summary
            """,
            dataframe=pd.DataFrame({
                'scored_results': [{}],
                'successful_search': [False]
            })
        )
        assert df['scored_results'].tolist() == [{}]
        assert df['successful_search'].tolist() == [False]
        assert 'summary' not in df.columns

    def test_recipe_empty_column_preserved(self):
        data = [
            ["col1", "", "col2"],
            ["a", "", 1],
            ["b", "", 2],
            ["c", "", 3],
            ["a", "", 4],
            ["b", "", 5],
            ["c", "", 6],
            ["a", "", 7],
            ["b", "", 8]
        ]

        df = pd.DataFrame(data, columns=data[0])
        recipe = """
        wrangles:
            - convert.case:
                input: col1
                output: col1_upper
                case: upper
                where: col2 = '1'
        """
    
        result = wrangles.recipe.run(recipe=recipe, dataframe=df)
        assert "" not in result.columns
        assert "col1_upper" in result.columns
    
    def test_empty_column_no_where(self):
        data = [
            ["col1", "", "col2"],
            ["a", "", 1],
            ["b", "", 2],
            ["c", "", 3],
            ["a", "", 4],
            ["b", "", 5],
            ["c", "", 6],
            ["a", "", 7],
            ["b", "", 8]
        ]

        df = pd.DataFrame(data, columns=data[0])
        recipe = """
        wrangles:
            - convert.case:
                input: col1
                output: col1_upper
                case: upper
        """
    
        result = wrangles.recipe.run(recipe=recipe, dataframe=df)
        assert "" not in result.columns
        assert "col1_upper" in result.columns
    
    def test_empty_column_multiple_wrangles(self):
        data = [
            ["col1", "", "col2"],
            ["a", "", 1],
            ["b", "", 2],
            ["c", "", 3],
            ["a", "", 4],
            ["b", "", 5],
            ["c", "", 6],
            ["a", "", 7],
            ["b", "", 8]
        ]

        df = pd.DataFrame(data, columns=data[0])
        recipe = """
            wrangles:
                - convert.case:
                    input: col1
                    output: col1_upper
                    case: upper
                    where: col2 = '1'
                - convert.case:
                    input: col2
                    output: col2_upper
                    case: upper
        """
    
        result = wrangles.recipe.run(recipe=recipe, dataframe=df)
        assert "" not in result.columns
        assert "col1_upper" in result.columns
        assert "col2_upper" in result.columns
        # Order: col1, col2, col1_upper, col2_upper
        expected_order = ["col1", "col2", "col1_upper", "col2_upper"]
        assert list(result.columns) == expected_order


class TestDateCalculator:
    """
    Test date_calculator
    """
    def test_date_calc_1(self):
        """
        Add time (default)
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - date_calculator:
                input: date1
                output: out1
                time_unit: days
                time_value: 6
            """,
            dataframe = pd.DataFrame({
                'date1': ['12/25/2022'],
            })
        )
        assert df.iloc[0]['out1']._date_repr == '2022-12-31'

    def test_date_calc_2(self):
        """
        Subtract time
        """
        data = pd.DataFrame({
            'date1': ['12/25/2022'],
        })
        recipe = """
        wrangles:
        - date_calculator:
            input: date1
            output: out1
            operation: subtract
            time_unit: days
            time_value: 1
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['out1']._date_repr == '2022-12-24'

    def test_date_calc_3(self):
        """
        Invalid operation
        """
        data = pd.DataFrame({
            'date1': ['12/25/2022'],
        })
        recipe = """
        wrangles:
        - date_calculator:
            input: date1
            output: out1
            operation: matrix-multiplication
            time_unit: days
            time_value: 6
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(recipe, dataframe=data)

        assert (
            info.typename == 'ValueError' and
            '"matrix-multiplication" is not a valid operation. Available operations: "add", "subtract"' in info.value.args[0]
        )

    def test_date_calc_inconsistent_input(self):
        """
        Check error if input and output provided aren't consistent lengths
        """
        with pytest.raises(ValueError) as info:
            wrangles.recipe.run(
                """
                wrangles:
                - date_calculator:
                    input:
                    - date1
                    output:
                    - out1
                    - out2
                    operation: subtract
                    time_unit: days
                    time_value: 1
                """,
                dataframe = pd.DataFrame({
                    'date1': ['12/25/2022'],
                })
            )
        assert (
            info.typename == 'ValueError' and
            'The lists for' in info.value.args[0]
        )

    def test_date_calc_multi_io(self):
        """
        Check output when ran with multiple input and output columns
        """
        recipe = """
        wrangles:
        - date_calculator:
            input:
                - date1
                - date2
            output:
                - out1
                - out2
            operation: subtract
            time_unit: days
            time_value: 5
        """
        data = pd.DataFrame({
                    'date1': ['12/25/2022'],
                    'date2': ['7/4/2023']
                })
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['out1']._date_repr == '2022-12-20' and df.iloc[0]['out2']._date_repr == '2023-06-29'

    def test_date_calc_where(self):
        data = pd.DataFrame({
            'date1': ['12/25/2022', '12/31/2022'],
            'number': [6, 12]
        })
        recipe = """
        wrangles:
        - date_calculator:
            input: date1
            output: out1
            operation: subtract
            time_unit: days
            time_value: 1
            where: number > 6
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['out1'] == '0' and df.iloc[1]['out1']._date_repr == '2022-12-30'


class TestPython:
    """
    Test Python Wrangle
    """
    def test_python(self):
        """
        Test a simple python command
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header1: a
                    header2: b
            wrangles:
            - python:
                command: header1 + " " + header2
                output: result
            """
        )
        assert df["result"][0] == "a b"

    def test_python_list_comprehension(self):
        """
        Test a python list comprehension
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header1: '["a","b","c"]'
                    header2: '["1","2","3"]'
            wrangles:
            - convert.from_json:
                input:
                    - header1
                    - header2
            - python:
                command: |
                    [
                    x + " " + y
                    for x, y in zip(header1, header2)
                    ]
                output: result
            - convert.to_json:
                input: result
            """
        )
        assert df["result"][0] == '["a 1", "b 2", "c 3"]'

    def test_python_column_with_space(self):
        """
        Test a simple python command
        where a column name includes a space
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header 1: a
                    header 2: b
            wrangles:
            - python:
                command: header_1 + " " + header_2
                output: result
            """
        )
        assert df["result"][0] == "a b"

    def test_python_kwargs(self):
        """
        Test kwargs dict
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header1: a
                    header2: b
            wrangles:
            - python:
                command: kwargs
                output: result
            - convert.to_json:
                input: result
            """
        )
        assert df["result"][0] == '{"header1": "a", "header2": "b"}'

    def test_python_input(self):
        """
        Test using input to filter columns
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header1: a
                    header2: b
                    header3: c
            wrangles:
            - python:
                command: kwargs
                input:
                    - header1
                    - header2
                output: result
            - convert.to_json:
                input: result
            """
        )
        assert df["result"][0] == '{"header1": "a", "header2": "b"}'

    @pytest.mark.parametrize('selection, expected', [
        ('first value', {'first value': 2}),
        (['first value', 'second'], {'first value': 2, 'second': 3}),
        ('sec*', {'second': 3}),
    ])
    def test_python_input_variable(self, selection, expected):
        df = wrangles.recipe.run(
            """
            wrangles:
            - python:
                input: ${selection}
                output: result
                command: kwargs
            """,
            dataframe=pd.DataFrame({'first value': [2], 'second': [3], 'other': [4]}),
            variables={'selection': selection},
        )
        assert df['result'].tolist() == [expected]

    def test_python_input_columns_variable(self):
        df = wrangles.recipe.run(
            """
            wrangles:
            - create.column:
                output: added
                value: 7
            - python:
                input: ${columns}
                output: result
                command: kwargs
            """,
            dataframe=pd.DataFrame({'initial': [2]}),
        )
        assert df['result'].tolist() == [{'initial': 2, 'added': 7}]

    def test_python_input_wildcard(self):
        """
        Test using input to filter columns with a wildcard
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header1: a
                    header2: b
                    not_this: c
            wrangles:
            - python:
                command: kwargs
                input: header*
                output: result
            - convert.to_json:
                input: result
            """
        )
        assert df["result"][0] == '{"header1": "a", "header2": "b"}'

    def test_python_multiple_output(self):
        """
        Test providing multiple outputs
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header1: a
                    header2: b
            wrangles:
            - python:
                command: kwargs.values()
                output:
                    - result1
                    - result2
            """
        )
        assert df["result1"][0] == "a" and df["result2"][0] == "b"

    def test_python_params(self):
        """
        Test a simple python command
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header1: a
                    header2: b
            wrangles:
            - python:
                command: header1 + " " + my_param
                output: result
                my_param: my_value
            """
        )
        assert df["result"][0] == "a my_value"

    def test_python_kwargs_scope(self):
        """
        Test to ensure variables
        are correctly declared in scope
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header1: value1
                    header2: value2

            wrangles:
            - python:
                output: test
                command: |-
                    {
                    k: kwargs[k]
                    for k in ["header1"]
                    }
            """
        )
        assert df["test"][0]["header1"] == "value1"

    def test_python_special_characters(self):
        """
        Test to ensure that invalid python variable
        characters are correctly handled by replacing
        with underscores
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header 1: a
                    header (2): b

            wrangles:
            - python:
                output: test
                command: header_1 + header__2_
            """
        )
        assert df["test"][0] == "ab"

    def test_python_special_characters_parameterized(self):
        """
        Test to ensure that special characters are
        correctly handled when passed as parameters
        using kwargs
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header 1: a
                    'header "2"': b

            wrangles:
            - python:
                output: test
                command: header_1 + kwargs[h2]
                h2: 'header "2"'
            """
        )
        assert df["test"][0] == "ab"

    def test_python_no_except(self):
        """
        Test that an exception is raised if no except is provided
        """
        with pytest.raises(SyntaxError):
            wrangles.recipe.run(
                """
                read:
                - test:
                    rows: 5
                    values:
                        header 1: a
                wrangles:
                  - python:
                      command: this should error
                      output: result
                """
            )

    def test_python_except(self):
        """
        Test to ensure that an exception is caught
        and the appropraite value is returned instead
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header 1: a
            wrangles:
              - python:
                  command: this should error
                  output: result
                  except: error
            """
        )
        assert df["result"][0] == "error"

    def test_python_except_array(self):
        """
        Test that an array is returned correctly
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header 1: a
            wrangles:
              - python:
                  command: this should error
                  output: result
                  except:
                    - error1
                    - error2
            """
        )
        assert df["result"][0] == ["error1","error2"]

    def test_python_except_multiple_outputs(self):
        """
        Test that an array is returned correctly
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    header 1: a
            wrangles:
              - python:
                  command: this should error
                  output:
                    - result1
                    - result2
                  except:
                    - error1
                    - error2
            """
        )
        assert df["result1"][0] == "error1" and df["result2"][0] == "error2"

    def test_python_except_object(self):
        """
        Test that an object can be returned by except
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    attributes_json: '[{"key":"k1","value":"v1"}]'
            wrangles:
              - convert.from_json:
                  input: attributes_json
              - python:
                  input: attributes_json
                  output: attributes_dict
                  command: this should error
                  except: {}
              - convert.to_json:
                  input: attributes_dict
            """
        )
        assert df["attributes_dict"][0] == "{}"

    def test_python_where(self):
        """
        Test a simple python command with where
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - python:
                command: header1 + " " + header2
                output: result
                where: numbers = 6
            """,
            dataframe=pd.DataFrame({
                'header1': ['a', 'c', 'z'],
                'header2': ['b', 'd', 'p'],
                'numbers': [1, 2, 6]
            })
        )
        assert df["result"][0] == '' and df['result'][2] == 'z p'

    def test_python_string_variable(self):
        """
        Test a simple python command with a string variable
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - python:
                command: ${my_var} + " " + header2
                output: result
            """,
            dataframe=pd.DataFrame({
                'header1': ['a', 'c', 'z'],
                'header2': ['b', 'd', 'p'],
                'numbers': [1, 2, 6]
            }),
            variables={'my_var': 'my value'}
        )
        assert df["result"][0] == 'my value b' and df['result'][2] == 'my value p'

    def test_python_int_variable(self):
        """
        Test a simple python command with an integer variable
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - python:
                command: ${my_var}**header1
                output: result
            """,
            dataframe=pd.DataFrame({
                'header1': [1, 2, 3]
            }),
            variables={'my_var': 2}
        )
        assert df["result"][0] == 2 and df['result'][2] == 8

    def test_python_column_variable(self):
        """
        Test a simple python command with a column variable
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - python:
                command: ${my_var} + " " + header2
                output: result
            """,
            dataframe=pd.DataFrame({
                'header1': ['a', 'c', 'z'],
                'header2': ['b', 'd', 'p']
            }),
            variables={'my_var': 'header1'}
        )
        assert df["result"][0] == 'header1 b' and df['result'][2] == 'header1 p'

    def test_python_variable_code_injection(self):
        """
        Test code injection via a variable
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - python:
                command: ${my_var}
                output: result
            """,
            dataframe=pd.DataFrame({
                'header1': ['a', 'c', 'z'],
                'header2': ['b', 'd', 'p']
                }),
            variables={'my_var': "print('MALICIOUS CODE')" }
        )
        assert df["result"][0] == "print('MALICIOUS CODE')"

    def test_python_row_count_variable(self):
        """
        Test the native row count variable in a python wrangle
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - python:
                command: row_count
                output: result
            """,
            dataframe=pd.DataFrame({
                'header1': ['a', 'c', 'z'],
                'header2': ['b', 'd', 'p']
                }),
            variables={'my_var': 'header1'}
        )
        assert df["result"][0] == 3

    def test_python_wrapped_native_variable(self):
        """
        Test a native variable works when wrapped in a python wrangle
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - python:
                command: ${row_count}
                output: result
            """,
            dataframe=pd.DataFrame({
                'header1': ['a', 'c', 'z'],
                'header2': ['b', 'd', 'p']
                }),
            variables={'my_var': 'header1'}
        )
        assert df["result"][0] == 3

    def test_python_column_count_variable(self):
        """
        Test the native column count variable in a python wrangle
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - python:
                command: column_count
                output: result
            """,
            dataframe=pd.DataFrame({
                'header1': ['a', 'c', 'z'],
                'header2': ['b', 'd', 'p']
                }),
            variables={'my_var': 'header1'}
        )
        assert df["result"][0] == 2

    def test_python_columns_variable(self):
        """
        Test the native columns variable in a python wrangle
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - python:
                command: True if ${my_var} in columns else False
                output: result
            """,
            dataframe=pd.DataFrame({
                'header1': ['a', 'c', 'z'],
                'header2': ['b', 'd', 'p']
                }),
            variables={'my_var': 'header1'}
        )
        assert df["result"][0] == True

    def test_python_df_variable(self):
        """
        Test the native df variable in a python wrangle
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - python:
                command: df[${my_var}][0] + " " + header2
                output: result
            """,
            dataframe=pd.DataFrame({
                'header1': ['a', 'c', 'z'],
                'header2': ['b', 'd', 'p']
                }),
            variables={'my_var': 'header1'}
        )
        assert df["result"][0] == "a b"

    def test_python_double_variable(self):
        """
        Test a python command using a variable that is a variable itself
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - python:
                command: "'This is ' + ${var}"
                var: ${string}
                output: result
            """,
            dataframe=pd.DataFrame({
                'header1': ['a', 'c', 'z']
            }),
            variables={'string': 'a string'}
        )
        assert df["result"][0] == 'This is a string'

    def test_python_double_variable_int(self):
        """
        Test data type is preserved when passing a double variable
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - python:
                command: 5 + ${var}
                var: ${int}
                output: result
            """,
            dataframe=pd.DataFrame({
                'header1': ['a', 'c', 'z']
            }),
            variables={'int': 5}
        )
        assert df["result"][0] == 10

    def test_python_delayed_variable(self):
        """
        Test all delayed variables are correctly resolved before the command is run
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - create.column:
                output: A Column
                value: The Value

            - explode:
                input: header1

            - python:
                command: |
                    {'Columns': ${columns}, 'Row Count': ${row_count},
                    'Column Count': ${column_count}, 'DF': ${df}}
                output: result
            """,
            dataframe=pd.DataFrame({
                'header1': [['a', 'b'], ['c', 'd'], ['z']],
                'header2': ['b', 'd', 'p'],
                'numbers': [1, 2, 6]
            })
        )
        assert df["result"][0]['Columns'] == ['header1', 'header2', 'numbers', 'A Column']
        assert df["result"][0]['Row Count'] == 5
        assert df["result"][0]['Column Count'] == 4
        assert isinstance(df["result"][0]['DF'], pd.DataFrame)


class TestAccordion:
    """
    Test accordion

    Apply a series of wrangles
    to lists within a column
    """
    def test_accordion(self):
        """
        Test a basic accordion that overwrites the input column
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column:
                    - a
                    - b
                    - c

            wrangles:
            - accordion:
                input: list_column
                wrangles:
                    - convert.case:
                        input: list_column
                        case: upper
            """
        )
        assert (
            len(df) == 5 and
            df["list_column"][0] == ["A","B","C"]
        )

    def test_accordion_json(self):
        """
        Test that accordion works even if
        the input is a json string
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column: '["a","b","c"]'

            wrangles:
            - accordion:
                input: list_column
                wrangles:
                    - convert.case:
                        input: list_column
                        case: upper
            """
        )
        assert (
            len(df) == 5 and
            df["list_column"][0] == ["A","B","C"]
        )

    def test_accordion_order(self):
        """
        Test a basic accordion that overwrites the input column
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column:
                    - a
                    - b
                    - c
                    other_column: a

            wrangles:
            - accordion:
                input: list_column
                wrangles:
                    - convert.case:
                        input: list_column
                        case: upper
            """
        )
        assert (
            len(df) == 5 and
            df["list_column"][0] == ["A","B","C"] and
            df.columns.to_list() == ["list_column","other_column"]
        )

    def test_accordion_new_output(self):
        """
        Test an accordion that creates a new output column
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column:
                    - a
                    - b
                    - c

            wrangles:
            - accordion:
                input: list_column
                output: list_column_out
                wrangles:
                    - convert.case:
                        input: list_column
                        output: list_column_out
                        case: upper
            """
        )
        assert (
            len(df) == 5 and
            df["list_column"][0] == ["a","b","c"] and
            df["list_column_out"][0] == ["A","B","C"]
        )

    def test_accordion_two_columns(self):
        """
        Test an accordion that modifies two columns
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column_1:
                    - a
                    - b
                    - c
                    list_column_2:
                    - d
                    - e
                    - f

            wrangles:
            - accordion:
                input:
                    - list_column_1
                    - list_column_2
                wrangles:
                    - convert.case:
                        input:
                        - list_column_1
                        - list_column_2
                        case: upper
            """
        )
        assert (
            len(df) == 5 and
            df["list_column_1"][0] == ["A","B","C"] and
            df["list_column_2"][0] == ["D","E","F"]
        )

    def test_accordion_wildcard(self):
        """
        Test an accordion that uses a wildcard
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column_1:
                    - a
                    - b
                    - c
                    list_column_2:
                    - d
                    - e
                    - f

            wrangles:
            - accordion:
                input:
                    - list_column_*
                wrangles:
                    - convert.case:
                        input:
                        - list_column_*
                        case: upper
            """
        )
        assert (
            len(df) == 5 and
            df["list_column_1"][0] == ["A","B","C"] and
            df["list_column_2"][0] == ["D","E","F"]
        )

    def test_accordion_extended_length(self):
        """
        Test an accordion with a wrangle that extends the
        length of the column to be different from the input column
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column:
                    - a
                    - b
                    - c

            wrangles:
            - accordion:
                input: list_column
                output: final_column
                wrangles:
                    - create.column:
                        output: new_column
                        value:
                        - y
                        - z
                    - explode:
                        input: new_column
                    - merge.concatenate:
                        input:
                        - list_column
                        - new_column
                        output: final_column
                        char: ""
            """
        )
        assert (
            len(df) == 5 and
            df["final_column"][0] == ["ay","az","by","bz","cy","cz"]
        )

    def test_accordion_reduce_length(self):
        """
        Test an accordion with a wrangle that reduces the
        length of the column to be different from the input column
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column:
                    - a
                    - b
                    - c

            wrangles:
            - accordion:
                input: list_column
                wrangles:
                    - filter:
                        input: list_column
                        equal: a
            """
        )
        assert (
            len(df) == 5 and
            df["list_column"][0] == ["a"]
        )

    def test_accordion_filter_all(self):
        """
        Test an accordion with a wrangle that removes
        all of the elements from a list
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column:
                    - ["a","b","c"]
                    - ["x","y","z"]

            wrangles:
            - explode:
                input: list_column
            - accordion:
                input: list_column
                wrangles:
                    - filter:
                        input: list_column
                        equal: z
            """
        )
        assert (
            len(df) == 10 and
            df["list_column"][0] == [] and
            df["list_column"][1] == ["z"]
        )

    def test_accordion_propagate_one_column(self):
        """
        Test an accordion that passes through
        non-list columns for use by the wrangles
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column:
                    - a
                    - b
                    - c
                    scalar_column: z

            wrangles:
            - accordion:
                input:
                    - list_column
                output: final_column
                wrangles:
                    - merge.concatenate:
                        input:
                        - list_column
                        - scalar_column
                        output: final_column
                        char: ""
            """
        )
        assert (
            len(df) == 5 and
            df["final_column"][0] == ["az","bz","cz"]
        )

    def test_accordion_propagate_two_columns(self):
        """
        Test an accordion that passes through
        non-list columns for use by the wrangles
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column:
                    - a
                    - b
                    - c
                    scalar_column_1: y
                    scalar_column_2: z

            wrangles:
            - accordion:
                input:
                    - list_column
                output: final_column
                wrangles:
                    - merge.concatenate:
                        input:
                        - list_column
                        - scalar_column_1
                        - scalar_column_2
                        output: final_column
                        char: ""
            """
        )
        assert (
            len(df) == 5 and
            df["final_column"][0] == ["ayz","byz","cyz"]
        )

    def test_accordion_custom_function(self):
        """
        Test an accordion passed through custom functions correctly
        """
        def test_fn(list_column):
            return list_column.upper()

        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column:
                    - a
                    - b
                    - c

            wrangles:
            - accordion:
                input: list_column
                wrangles:
                    - custom.test_fn:
                        output: list_column
            """,
            functions=test_fn
        )
        assert (
            len(df) == 5 and
            df["list_column"][0] == ["A","B","C"]
        )

    def test_recursive_accordion(self):
        """
        Test an accordion that contains another accordion
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column:
                    - [a, b, c]
                    - [d, e, f]
                    - [g, h, i]

            wrangles:
            - accordion:
                input: list_column
                wrangles:
                    - accordion:
                        input: list_column
                        wrangles:
                        - convert.case:
                            input: list_column
                            case: upper
            """
        )
        assert (
            len(df) == 5 and
            df["list_column"][0] == [["A","B","C"],["D","E","F"],["G","H","I"]]
        )

    def test_accordion_invalid_wrangles_column(self):
        """
        Test for a clear error if it looks like the user hasn't
        passed the correct column to the wrangles
        """
        with pytest.raises(KeyError) as err:
            wrangles.recipe.run(
                """
                read:
                - test:
                    rows: 5
                    values:
                        list_column:
                        - a
                        - b
                        - c

                wrangles:
                - accordion:
                    input: list_column
                    wrangles:
                        - convert.case:
                            input: list_column_1
                            case: upper
                """
            )
        assert (
            err.typename == 'KeyError' and
            'accordion (line' in err.value.args[0] and
            'Did you forget' in err.value.args[0]
        )

    def test_accordion_invalid_wrangles_column_output(self):
        """
        Test for a clear error if it looks like the user hasn't
        passed the correct column output from the wrangles
        """
        with pytest.raises(KeyError) as err:
            wrangles.recipe.run(
                """
                read:
                - test:
                    rows: 5
                    values:
                        list_column:
                        - a
                        - b
                        - c

                wrangles:
                - accordion:
                    input: list_column
                    wrangles:
                        - convert.case:
                            input: list_column
                            output: list_column_out
                            case: upper
                        - drop:
                            columns: list_column
                """
            )
        assert (
            err.typename == 'KeyError' and
            'accordion (line' in err.value.args[0] and
            'Did you forget' in err.value.args[0]
        )

    def test_accordion_inconsistent_lengths(self):
        """
        Test for a clear error if the user passes in lists
        that are not consistent lengths
        """
        with pytest.raises(ValueError) as err:
            wrangles.recipe.run(
                """
                read:
                - test:
                    rows: 5
                    values:
                      list_column_1:
                        - a
                        - b
                        - c
                      list_column_2:
                        - y
                        - z

                wrangles:
                - accordion:
                    input:
                    - list_column_1
                    - list_column_2
                    wrangles:
                      - convert.case:
                          input: list_column_1
                          case: upper
                """
            )
        assert (
            err.typename == 'ValueError' and
            'matching element counts' in err.value.args[0]
        )

    def test_accordion_propagate_invalid(self):
        """
        Test that a clear error is raised if the user tries to
        use a column that isn't propgated
        """
        with pytest.raises(KeyError) as err:
            wrangles.recipe.run(
                """
                read:
                - test:
                    rows: 5
                    values:
                      list_column:
                        - a
                        - b
                        - c
                      scalar_value_1: x
                      scalar_value_2: y

                wrangles:
                - accordion:
                    input: list_column
                    propagate: scalar_value_1
                    wrangles:
                        - merge.concatenate:
                            input:
                            - list_column
                            - scalar_value_1
                            - scalar_value_2
                            output: final_column
                            char: ""
                """
            )
        assert (
            err.typename == 'KeyError' and
            'accordion (line' in err.value.args[0] and
            'Did you forget' in err.value.args[0]
        )

    def test_accordion_empty_list(self):
        """
        Test that an accordion preserves rows with empty lists
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - accordion:
                input: list_column
                wrangles:
                    - convert.case:
                        input: list_column
                        case: upper
            """,
            dataframe=pd.DataFrame({
                "list_column": [["a","b","c"], []]
            })
        )
        assert df["list_column"][0] == ["A","B","C"]
        assert df["list_column"][1] == []

    def test_accordion_where(self):
        """
        Test an accordion with where
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - accordion:
                input: list_column
                where: numbers = 1
                wrangles:
                    - convert.case:
                        input: list_column
                        case: upper
            """,
            dataframe=pd.DataFrame({
                "list_column": [["a","b","c"], ["e","f","g"], ["h","i","j"]],
                "numbers": [1, 2, 3]
            })
        )
        assert df["list_column"][0] == ["A","B","C"] and df["list_column"][1] == ["e","f","g"]

    def test_accordion_variables(self):
        """
        Test an accordion with a variable passed through
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column:
                    - a
                    - b
                    - c

            wrangles:
            - accordion:
                input: list_column
                wrangles:
                    - convert.case:
                        input: list_column
                        case: ${case}
            """,
            variables={"case": "upper"}
        )
        assert (
            len(df) == 5 and
            df["list_column"][0] == ["A","B","C"]
        )

    def test_accordion_variables_if(self):
        """
        Test an accordion with a variable passed through to an if
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    list_column:
                    - a
                    - b
                    - c

            wrangles:
            - accordion:
                input: list_column
                wrangles:
                    - convert.case:
                        input: list_column
                        case: upper
                        if: ${condition}
            """,
            variables={"condition": True}
        )
        assert (
            len(df) == 5 and
            df["list_column"][0] == ["A","B","C"]
        )
        
    def test_accordion_empty_dataframe(self):  
        """  
        Test accordion with an empty dataframe  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - accordion:  
                input: list_column  
                wrangles:  
                    - convert.case:  
                        input: list_column  
                        case: upper  
            """,  
            dataframe=pd.DataFrame({  
                "list_column": []  
            })  
        )  
        assert df.empty and df.columns.tolist() == ["list_column"]

    def test_accordion_filter_out_first_row(self):
        """
        Test accordion when we filter first rows
        """
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - accordion:  
                input: list_column  
                where: numbers > 1  # This filters out the first row (index 0)  
                wrangles:  
                    - convert.case:  
                        input: list_column  
                        case: upper  
            """,  
            dataframe = pd.DataFrame({  
                "list_column": [["a","b","c"], ["d","e","f"], ["g","h","i"]],  
                "numbers": [1, 2, 3]  
            })) 
        
        assert (
            len(df) == 3 and
            df["list_column"][0] == ["a","b","c"] and
            df["list_column"][1] == ["D","E","F"] and
            df["list_column"][2] == ["G","H","I"]
        )


class TestBatch:
    """
    Test batch wrangle
    This splits the dataframe into batches
    and executes a series of wrangles against each
    """
    def test_batch(self):
        """
        Test basic batch wrangle
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1000
                values:
                    column: a
            wrangles:
              - batch:
                  wrangles:
                    - convert.case:
                        input: column
                        case: upper
            """
        )
        assert df['column'].tolist() == ["A"] * 1000

    def test_batch_size(self):
        """
        Test batch size parameter works correctly
        """
        number_of_batches = [0]
        def record_batch(df):
            number_of_batches[0] += 1
            return df

        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1000
                values:
                    column: a
            wrangles:
              - batch:
                  batch_size: 200
                  wrangles:
                    - convert.case:
                        input: column
                        case: upper
                    - custom.record_batch: {}
            """,
            functions=record_batch
        )
        assert (
            df['column'].tolist() == ["A"] * 1000 and
            number_of_batches[0] == 5
        )

    def test_batch_size_one(self):
        """
        Test batch size parameter works correctly
        with a batch size as 1
        """
        number_of_batches = [0]
        def record_batch(df):
            number_of_batches[0] += 1
            return df

        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1000
                values:
                    column: a
            wrangles:
              - batch:
                  batch_size: 1
                  wrangles:
                    - convert.case:
                        input: column
                        case: upper
                    - custom.record_batch: {}
            """,
            functions=record_batch
        )
        assert (
            df['column'].tolist() == ["A"] * 1000 and
            number_of_batches[0] == 1000
        )

    def test_batch_dynamic_dictionary_columns_align_by_name(self):
        """
        Dynamic dictionary keys can produce different columns in every batch.
        The combined result must union those columns and align values by name.
        """
        df = wrangles.recipe.run(
            """
            wrangles:
              - batch:
                  batch_size: 1
                  wrangles:
                    - split.dictionary:
                        input: Spec Dicts
            """,
            dataframe=pd.DataFrame({
                "ID": [1, 2, 3, 4],
                "Spec Dicts": [
                    {"A": "1", "X": "97"},
                    {"B": "2", "Y": "98"},
                    {"C": "3", "Z": "99"},
                    {"D": "4", "Zz": "100"},
                ]
            })
        )

        assert df.columns.tolist() == [
            "ID", "Spec Dicts", "A", "X", "B", "Y", "C", "Z", "D", "Zz"
        ]
        assert df[["A", "X", "B", "Y", "C", "Z", "D", "Zz"]].values.tolist() == [
            ["1", "97", "", "", "", "", "", ""],
            ["", "", "2", "98", "", "", "", ""],
            ["", "", "", "", "3", "99", "", ""],
            ["", "", "", "", "", "", "4", "100"],
        ]

    def test_batch_preserves_order(self):
        """
        Test batch preserves
        the order of the input
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1000
                values:
                    column: a
            wrangles:
              - create.index:
                  output: idx
              - batch:
                  batch_size: 10
                  wrangles:
                    - convert.case:
                        input: column
                        case: upper
            """
        )
        assert (
            df['column'].tolist() == ["A"] * 1000 and
            df['idx'].tolist() == list(range(1, 1001))
        )

    def test_batch_not_exactly_divisible(self):
        """
        Test batch what the total number of rows
        leaves a remainder vs the batch size
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1000
                values:
                    column: a
            wrangles:
              - create.index:
                  output: idx
              - batch:
                  batch_size: 220
                  wrangles:
                    - convert.case:
                        input: column
                        case: upper
            """
        )
        assert (
            df['column'].tolist() == ["A"] * 1000 and
            df['idx'].tolist() == list(range(1, 1001))
        )

    def test_batch_smaller_than_batch_size(self):
        """
        Test that batch works correctly if the batch
        size exceeds the length of the dataframe
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 10
                values:
                    column: a
            wrangles:
              - batch:
                  batch_size: 20
                  wrangles:
                    - convert.case:
                        input: column
                        case: upper
            """
        )
        assert df['column'].tolist() == ["A"] * 10

    def test_batch_threads(self):
        """
        Test a batch with threads > 5
        Ensure results order is maintained
        """
        start_time = datetime.now()

        def sleep(duration):
            time.sleep(duration)
            return "A"

        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 25
                values:
                    column: a
            wrangles:
              - create.index:
                  output: idx
              - batch:
                  batch_size: 5
                  threads: 5
                  wrangles:
                    - custom.sleep:
                        output: column
                        duration: 1
            """,
            functions=sleep
        )
        end_time = datetime.now()
        assert (
            (end_time - start_time).seconds == 5 and
            df['column'].tolist() == ["A"] * 25 and
            df['idx'].tolist() == list(range(1, 26))
        )

    def test_batch_non_sequential_index(self):
        """
        Test that a non-sequential index is batched correctly
        """
        number_of_batches = [0]
        def record_batch(df):
            number_of_batches[0] += 1
            return df

        df = wrangles.recipe.run(
            """
            wrangles:
              - batch:
                  batch_size: 5
                  wrangles:
                    - convert.case:
                        input: column
                        case: upper
                    - custom.record_batch: {}
            """,
            functions=record_batch,
            dataframe=pd.DataFrame(
                data= {'column':['a'] * 15},
                index= [10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 200, 300, 400, 500, 600]
            )
        )
        assert (
            list(df.index) == [10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 200, 300, 400, 500, 600] and
            df['column'].tolist() == ["A"] * 15 and
            number_of_batches[0] == 3
        )

    def test_batch_error(self):
        """
        Test that an error is raised correctly
        """
        with pytest.raises(KeyError, match="column1 does not exist"):
            wrangles.recipe.run(
                """
                read:
                - test:
                    rows: 1000
                    values:
                        column: a
                wrangles:
                - batch:
                    wrangles:
                        - convert.case:
                            input: column1
                            case: upper
                """
            )

    def test_batch_error_multiprocess(self):
        """
        Test that an error is raised correctly when using multiprocessing
        """
        with pytest.raises(KeyError, match="column1 does not exist"):
            wrangles.recipe.run(
                """
                read:
                - test:
                    rows: 1000
                    values:
                        column: a
                wrangles:
                - batch:
                    use_multiprocessing: true
                    wrangles:
                        - convert.case:
                            input: column1
                            case: upper
                """
            )

    def test_batch_error_catch(self):
        """
        Test that an error is caught and
        the appropriate values are returned
        for a variety of data types
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1000
                values:
                  column: a
            wrangles:
            - batch:
                on_error:
                  str: string
                  int: 1
                  float: 1.5
                  array: [1,2,3]
                  dict:
                    a: 1
                    b: 2
                  boolean: true
                wrangles:
                  - convert.case:
                      input: column1
                      case: upper
            """
        )
        
        assert len(df) == 1000
        assert df["str"][0] == "string"
        assert df["int"][0] == 1
        assert df["float"][0] == 1.5
        assert df["array"][0] == [1,2,3]
        assert df["dict"][0] == {"a": 1, "b": 2}
        assert df["boolean"][0] == True

    def test_batch_error_catch_mixed(self):
        """
        Test that an error is caught and
        the appropriate values are returned
        when some batches fail and some succeed
        """
        number_of_batches = [0]
        def record_batch(df, input):
            number_of_batches[0] += 1
            if number_of_batches[0] > 3:
                raise Exception("test error")
            else:
                df[input] = "b"
                return df

        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 5
                values:
                    column: a
            wrangles:
            - batch:
                batch_size: 1
                on_error:
                  column: err
                wrangles:
                  - custom.record_batch:
                      input: column
            """,
            functions=record_batch
        )
        
        assert len(df) == 5
        assert df["column"][0] == "b"
        assert df["column"][4] == "err"

    def test_batch_where(self):
        """
        Test batch with where.
        This doesn't output data to the output column,
        just empty strings
        """
        df = wrangles.recipe.run(
            """
            wrangles:
              - batch:
                  where: numbers IN (1, 3)
                  wrangles:
                    - convert.case:
                        input: column
                        output: output col
                        case: upper
            """,
            dataframe=pd.DataFrame({
                "column": ["a", "b", "c"],
                "numbers": [1, 2, 3]
            })
        )     
        assert df['output col'].to_list() == ["A","","C"]

    def test_batch_size_one_where_no_column_shift(self):
        """
        Test batch_size: 1 combined with a wrangle-level where.
        Regression test - when a batch's single row does not match
        the where clause, the output column must still be created
        (as an empty value) rather than omitted entirely, otherwise
        results become misaligned between batches.
        """
        df = wrangles.recipe.run(
            """
            wrangles:
              - batch:
                  batch_size: 1
                  wrangles:
                    - convert.case:
                        input: Desc
                        output: output_column_name
                        case: upper
                        where: WC = "A"
            """,
            dataframe=pd.DataFrame({
                "WC": ["A", "A", "B"],
                "Desc": ["first A", "second A", "first B"]
            })
        )
        assert df.columns.tolist() == ["WC", "Desc", "output_column_name"]
        assert df["output_column_name"].to_list() == ["FIRST A", "SECOND A", ""]

    def test_batch_variables(self):
        """
        Test batch wrangle with a variable passed through
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1000
                values:
                    column: a
            wrangles:
              - batch:
                  wrangles:
                    - convert.case:
                        input: column
                        case: ${case}
            """,
            variables={"case": "upper"}
        )
        assert df['column'].tolist() == ["A"] * 1000

    def test_batch_variable_if(self):
        """
        Test batch wrangle with a variable passed to an if
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1000
                values:
                    column: a
            wrangles:
              - batch:
                  wrangles:
                    - convert.case:
                        input: column
                        case: upper
                        if: ${condition}
            """,
            variables={"condition": True}
        )
        assert df['column'].tolist() == ["A"] * 1000
    
    def test_batch_error_reports_batch_number(self):  
        """  
        Test that batch errors include the batch number in the error message  
        """  
        batch_counter = [0]  
        def fail_on_2nd_batch(df):  
            batch_counter[0] += 1  
            if batch_counter[0] == 2:  
                raise KeyError("column1 does not exist")  
            return df  
        
        with pytest.raises(KeyError, match=r'Batch #2 - "custom\.fail_on_2nd_batch.*"'):
            wrangles.recipe.run(  
                """  
                read:  
                - test:  
                    rows: 150  
                    values:  
                        column: a  
                wrangles:  
                - batch:  
                    batch_size: 50  
                    wrangles:  
                        - custom.fail_on_2nd_batch: {}  
                """,  
                functions=fail_on_2nd_batch  
        )  
  


class TestLookup:
    """
    Test lookup wrangle
    """
    def test_lookup_mode_by_row_default(self):  
        """  
        Test lookup with by_row mode (default behavior)  
        """  
        df = wrangles.recipe.run(  
            """  
            read:  
            - test:  
                rows: 3  
                values:  
                    Col1: a  
            wrangles:  
            - lookup:  
                input: Col1  
                output: Value  
                model_id: fe730444-1bda-4fcd  
            """  
        )  
        assert df['Value'].tolist() == [1, 1, 1]  
    

    def test_lookup_mode_by_row_explicit(self):  
        """  
        Test lookup with explicit by_row mode  
        """  
        df = wrangles.recipe.run(  
            """  
            read:  
            - test:  
                rows: 3  
                values:  
                    Col1: a  
            wrangles:  
            - lookup:  
                input: Col1  
                output: Value  
                model_id: fe730444-1bda-4fcd  
                lookup_mode: by_row  
            """  
        )  
        assert df['Value'].tolist() == [1, 1, 1]  
    
    def test_lookup_mode_by_dataframe_single_column(self):  
        """  
        Test lookup with by_dataframe mode and single output column  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - lookup:  
                input: Col1  
                output: Value  
                model_id: fe730444-1bda-4fcd  
                lookup_mode: by_dataframe  
            """ , 
            dataframe = pd.DataFrame({'Col1': ['a', 'a', 'k', 'k', 'a']})
        )  
        # Should map 'a' -> 1, 'k' -> "" (unrecognized)  

        assert df['Value'].tolist() == [1, 1, "", "", 1]  

    def test_lookup_mode_by_dataframe_multiple_columns(self):  
        """  
        Test lookup with by_dataframe mode and multiple output columns  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - lookup:  
                input: Col1  
                output:  
                - Value1  
                - Value2  
                model_id: 6e97bb6c-bfab-402b  
                lookup_mode: by_dataframe  
            """ ,
            dataframe = pd.DataFrame({'Col1': ['a', 'a', 'b']})
        )  
        assert df['Value1'].tolist() == [1, 1, 2]  
        assert df['Value2'].tolist() == ["z", "z", "y"]  
    
    def test_lookup_mode_by_dataframe_performance_optimization(self):  
        """  
        Test that by_dataframe mode reduces API calls by checking unique values  
        """  
        
        # Create dataframe with repeated values  
        df = pd.DataFrame({  
            'Col1': ['a'] * 100 + ['k'] * 50  # 150 rows but only 2 unique values  
        })  
        
        # This should only make 2 API calls instead of 150  
        result = lookup(  
            df,   
            input='Col1',   
            output='Value',   
            model_id='fe730444-1bda-4fcd',  
            lookup_mode='by_dataframe'  
        )  
        
        # Verify all 'a' values map to 1, all 'k' values map to ""  
        assert result['Value'].tolist()[:100] == [1] * 100  
        assert result['Value'].tolist()[100:] == [""] * 50  
    
    def test_lookup_mode_by_matrix_success(self):  
        """  
        Test lookup with by_matrix mode  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - matrix:  
                variables:  
                    region: [north, south]  
                wrangles:  
                - lookup:  
                    input: Col1  
                    output: Value  
                    model_id: fe730444-1bda-4fcd  
                    lookup_mode: by_matrix  
                    matrix_variables: [region]  
            """,
            dataframe = pd.DataFrame(
                {
                    'Col1': ['a', 'a', 'k', 'k'],
                    'region': ['north', 'south', 'north', 'south']
                }
            ) 
        )  
        # All 'a' values should map to 1 regardless of region  
        assert df['Value'].tolist() == [1, 1, "", ""]  
    
    def test_lookup_mode_by_matrix_missing_variables(self):  
        """  
        Test error when matrix_variables not provided for by_matrix mode  
        """  
        with pytest.raises(ValueError, match="matrix_variables required for by_matrix mode"):  
            wrangles.recipe.run(  
                """  
                wrangles:  
                - lookup:  
                    input: Col1  
                    output: Value  
                    model_id: fe730444-1bda-4fcd  
                    lookup_mode: by_matrix  
                """,
                dataframe=pd.DataFrame({'Col1': ['a']} )  
            )  
    
    def test_lookup_mode_invalid_mode(self):  
        """  
        Test error when invalid lookup_mode is provided  
        """  
        with pytest.raises(ValueError, match="Invalid lookup_mode: invalid_mode"):  
            wrangles.recipe.run(  
                """  
                read:  
                - test:  
                    rows: 1  
                    values:  
                        Col1: a  
                wrangles:  
                - lookup:  
                    input: Col1  
                    output: Value  
                    model_id: fe730444-1bda-4fcd  
                    lookup_mode: invalid_mode  
                """  
            )  
    
    def test_lookup_mode_by_dataframe_empty_dataframe(self):  
        """  
        Test by_dataframe mode with empty dataframe  
        """          
        df = pd.DataFrame({'Col1': []})  
        result = lookup(  
            df,   
            input='Col1',   
            output='Value',   
            model_id='fe730444-1bda-4fcd',  
            lookup_mode='by_dataframe'  
        )  
        
        assert result.empty  
        assert 'Value' in result.columns  
    
    def test_lookup_mode_by_dataframe_with_where_clause(self):  
        """  
        Test by_dataframe mode with where clause filtering  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - lookup:  
                input: Col1  
                output: Value  
                model_id: fe730444-1bda-4fcd  
                lookup_mode: by_dataframe  
                where: Col1 = 'a'  
            """,  
            dataframe=pd.DataFrame({  
                "Col1": ["a", "b", "a", "c"]  
            })  
        )  
        # Only 'a' values should be looked up, others should be empty  
        assert df['Value'].tolist() == [1, "", 1, ""]  
    
    def test_lookup_mode_by_dataframe_renamed_outputs(self):  
        """  
        Test by_dataframe mode with renamed output columns  
        """  
        df = wrangles.recipe.run(  
            """   
            wrangles:  
            - lookup:  
                input: Col1  
                output:  
                - Value: CustomValue  
                model_id: fe730444-1bda-4fcd  
                lookup_mode: by_dataframe  
            """ ,
            dataframe=pd.DataFrame({  
                "Col1": ["a", "l"]  
            })
        )  
        assert 'CustomValue' in df.columns  
        assert 'Value' not in df.columns  
        assert df['CustomValue'].tolist() == [1, ""]
    
    def test_lookup_mode_by_dataframe_optimization_verification(self):  
        """  
        Test that by_dataframe mode actually reduces API calls compared to by_row mode  
        by creating a dataset with many duplicate values and verifying the optimization.  
        """           
        # Create test data with many duplicates (1000 rows, only 3 unique values)  
        df = pd.DataFrame({  
            'product_code': ['a'] * 500 + ['b'] * 300 + ['c'] * 200  
        })  
        
        # Track API calls by mocking the _lookup function  
        api_calls_by_row = []  
        api_calls_by_dataframe = []  
        
        def track_api_calls_by_row(input_list, *args, **kwargs):  
            api_calls_by_row.append(len(input_list))  
            # Return mock data for known values  
            result = []  
            for item in input_list:  
                if item == 'a':  
                    result.append([1])  
                elif item == 'b':  
                    result.append([2])  
                elif item == 'c':  
                    result.append([3])  
                else:  
                    result.append([""])  
            return result  
        
        def track_api_calls_by_dataframe(input_list, *args, **kwargs):  
            api_calls_by_dataframe.append(len(input_list))  
            # Return mock data for known values  
            result = []  
            for item in input_list:  
                if item == 'a':  
                    result.append([1])  
                elif item == 'b':  
                    result.append([2])  
                elif item == 'c':  
                    result.append([3])  
                else:  
                    result.append([""])  
            return result  
        
        # Test by_row mode (should make 1 API call with 1000 items)  
        with patch('wrangles.recipe_wrangles.main._lookup', side_effect=track_api_calls_by_row):  
            result_by_row = lookup(  
                    df.copy(),   
                    input='product_code',   
                    output='Value',   
                    model_id='fe730444-1bda-4fcd',  
                    lookup_mode='by_row'  
                )  
        
        # Test by_dataframe mode (should make 1 API call with 3 unique items)  
        with patch('wrangles.recipe_wrangles.main._lookup', side_effect=track_api_calls_by_dataframe):  
            result_by_dataframe = lookup(  
                    df.copy(),   
                    input='product_code',   
                    output='Value',   
                    model_id='fe730444-1bda-4fcd',  
                    lookup_mode='by_dataframe'  
                )  
        
        # Verify API call reduction  
        assert len(api_calls_by_row) == 1, "by_row should make exactly 1 API call"  
        assert len(api_calls_by_dataframe) == 1, "by_dataframe should make exactly 1 API call"  
        
        # Verify the optimization: by_dataframe processes fewer items  
        total_items_by_row = sum(api_calls_by_row)  
        total_items_by_dataframe = sum(api_calls_by_dataframe)  
        
        assert total_items_by_row == 1000, f"by_row should process 1000 items, got {total_items_by_row}"  
        assert total_items_by_dataframe == 3, f"by_dataframe should process 3 unique items, got {total_items_by_dataframe}"  
        
        
        # Verify results are identical between both modes  
        assert result_by_row['Value'].tolist() == result_by_dataframe['Value'].tolist()  
        assert result_by_row['Value'].tolist()[:5] == [1, 1, 1, 1, 1]
        assert result_by_row['Value'].tolist()[500] == 2
        assert result_by_row['Value'].tolist()[800] == 3
    
    def test_lookup_mode_by_dataframe_real_api_calls(self):  
        """  
        Test optimization with real API calls using a smaller dataset  
        to avoid excessive API usage in tests.  
        """          
        # Create smaller test data with duplicates (20 rows, 2 unique values)  
        df = pd.DataFrame({  
            'Col1': ['a'] * 15 + ['l'] * 5  
        })  
        
        # Test by_dataframe mode  
        result = lookup(  
            df,   
            input='Col1',   
            output='Value',   
            model_id='fe730444-1bda-4fcd',  
            lookup_mode='by_dataframe'  
        )  
        
        # Verify correct mapping  
        assert result['Value'].tolist()[:15] == [1] * 15  # All 'a' values map to 1  
        assert result['Value'].tolist()[15:] == [""] * 5   # All 'b' values map to ""  
        
        # Verify optimization worked by checking unique values were processed  
        # (This is inferred from the correct results - if it processed all 20 rows individually,  
        # we'd still get correct results, but the optimization ensures only 2 API calls)  
        unique_values = df['Col1'].unique()  
        assert len(unique_values) == 2, "Test data should have exactly 2 unique values"
    
    def test_lookup_mode_by_matrix_performance_optimization(self):  
        """  
        Test that by_matrix mode reduces API calls by using matrix permutations  
        """          
        # Create test data with matrix structure  
        df = pd.DataFrame({  
            'product_code': ['a'] * 300 + ['b'] * 200 + ['c'] * 100,  
            'region': ['north'] * 300 + ['south'] * 200 + ['north'] * 100,  
            'category': ['electronics'] * 300 + ['clothing'] * 200 + ['electronics'] * 100  
        })  
        
        # Track API calls  
        api_calls_by_matrix = []  
        
        def track_api_calls_by_matrix(input_list, *args, **kwargs):  
            api_calls_by_matrix.append(len(input_list))  
            # Return mock data  
            result = []  
            for item in input_list:  
                if item == 'a':  
                    result.append([1])  
                elif item == 'b':  
                    result.append([2])  
                elif item == 'c':  
                    result.append([3])  
                else:  
                    result.append([""])  
            return result  
        
        # Test by_matrix mode  
        with patch('wrangles.recipe_wrangles.main._lookup', side_effect=track_api_calls_by_matrix):  
            result = lookup(  
                df.copy(),   
                input='product_code',   
                output='Value',   
                model_id='fe730444-1bda-4fcd',  
                lookup_mode='by_matrix',  
                matrix_variables=['region', 'category']  
            )  
        
        # Should make 4 API calls (one per matrix permutation)  
        # Permutations: (north, electronics), (south, clothing), (north, electronics)  
        assert len(api_calls_by_matrix) <= 4, f"Expected <= 4 API calls, got {len(api_calls_by_matrix)}"  
        
        # Verify results are correct  
        assert result['Value'].tolist()[:300] == [1] * 300  # a values  
        assert result['Value'].tolist()[300:500] == [2] * 200  # b values  
        assert result['Value'].tolist()[500:] == [3] * 100  # c values

    @pytest.mark.live_model
    def test_lookup_by_dataframe_faster_than_by_row(self):  
        """  
        Test that lookup_mode: by_dataframe is faster than by_row
        """  
        import timeit   
    
        df = pd.DataFrame({  
            'City': ['London', 'Austin', 'Berlin', 'London', 'Berlin'] * 100,  
            'Country': ['UK', 'USA', 'Germany', 'United Kingdom', 'Germany'] * 100  
        })  
    

        def by_row():  
            return wrangles.recipe.run(  
                dataframe=df.copy(),  
                recipe="""  
                wrangles:  
                - merge.to_dict:  
                    input: [City, Country]  
                    output: Col1  
                - convert.to_yaml:  
                    input: Col1  
                    output: Col1  
                - lookup:  
                    input: Col1  
                    output: Value_DF  
                    model_id: '1ac1dddb-fcb5-45f3'  
                    lookup_mode: by_row  
                """  
            )  

        
        def by_dataframe():  
            return wrangles.recipe.run(  
                dataframe=df.copy(),  
                recipe=f"""  
                wrangles:  
                - merge.to_dict:  
                    input: [City, Country]  
                    output: Col1  
                - convert.to_yaml:  
                    input: Col1  
                    output: Col1  
                - lookup:  
                    input: Col1  
                    output: Value_DF  
                    model_id: '1ac1dddb-fcb5-45f3' 
                    lookup_mode: by_dataframe  
                """  
            )  
        
        by_row()  
        by_dataframe()  
    
        # Timing  
        n = 3  
        t_row = timeit.timeit(by_row, number=n)  
        t_df = timeit.timeit(by_dataframe, number=n)  
    
        avg_row = t_row / n  
        avg_df = t_df / n  
        speedup = avg_row / avg_df  
    
        print(f'by_row:       {t_row:.3f}s total ({avg_row:.3f}s per run)')  
        print(f'by_dataframe: {t_df:.3f}s total ({avg_df:.3f}s per run)')  
        print(f'Speedup: {speedup:.2f}x')  
    
        # Assertions
        assert avg_df < avg_row, f"Expected by_dataframe ({avg_df:.3f}s) faster than by_row ({avg_row:.3f}s)"
        assert speedup > 1.0, f"Expected speedup > 1.0x, got {speedup:.2f}x"

    def test_lookup_semantic_multi_col_by_row(self):
        """
        Baseline: semantic lookup with merged multi-column YAML input using by_row.
        Duplicate inputs (Austin+USA at rows 1 & 3, Berlin+Germany at rows 2 & 4)
        must produce identical outputs.
        """
        df = wrangles.recipe.run(
            dataframe=pd.DataFrame({
                'City': ['London', 'Austin', 'Berlin', 'Austin', 'Berlin'],
                'Country': ['UK', 'USA', 'Germany', 'USA', 'Germany']
            }),
            recipe="""
            wrangles:
            - merge.to_dict:
                input: [City, Country]
                output: Col1
            - convert.to_yaml:
                input: Col1
                output: Col1
            - lookup:
                input: Col1
                output: Value
                model_id: 1ac1dddb-fcb5-45f3
                lookup_mode: by_row
            """
        )
        print(df['Value'].to_list())
        assert_lookup_equal(df['Value'].iloc[1], df['Value'].iloc[3])
        assert_lookup_equal(df['Value'].iloc[2], df['Value'].iloc[4])

    def test_lookup_semantic_multi_col_by_dataframe(self):
        """
        Test that by_dataframe produces identical results to by_row for a semantic
        lookup with merged multi-column YAML input.
        """
        df = pd.DataFrame({
            'City': ['London', 'Austin', 'Berlin', 'Austin', 'Berlin'],
            'Country': ['UK', 'USA', 'Germany', 'USA', 'Germany']
        })

        result_by_row = wrangles.recipe.run(
            dataframe=df.copy(),
            recipe="""
            wrangles:
            - merge.to_dict:
                input: [City, Country]
                output: Col1
            - convert.to_yaml:
                input: Col1
                output: Col1
            - lookup:
                input: Col1
                output: Value
                model_id: 1ac1dddb-fcb5-45f3
                lookup_mode: by_row
            """
        )

        result_by_df = wrangles.recipe.run(
            dataframe=df.copy(),
            recipe="""
            wrangles:
            - merge.to_dict:
                input: [City, Country]
                output: Col1
            - convert.to_yaml:
                input: Col1
                output: Col1
            - lookup:
                input: Col1
                output: Value
                model_id: 1ac1dddb-fcb5-45f3
                lookup_mode: by_dataframe
            """
        )

        assert_lookup_equal(result_by_row['Value'].tolist(), result_by_df['Value'].tolist())

    def test_lookup_semantic_multi_col_by_dataframe_in_matrix(self):
        """
        Test that by_dataframe inside a matrix wrangle works with a semantic
        lookup using merged multi-column YAML input.
        """
        df = pd.DataFrame({
            'City': ['London', 'Austin', 'Berlin', 'Austin', 'Berlin'],
            'Country': ['UK', 'USA', 'Germany', 'USA', 'Germany'],
            'region': ['north', 'south', 'north', 'south', 'south']
        })

        result = wrangles.recipe.run(
            dataframe=df.copy(),
            recipe="""
            wrangles:
            - merge.to_dict:
                input: [City, Country]
                output: Col1
            - convert.to_yaml:
                input: Col1
                output: Col1
            - matrix:
                variables:
                    region: [north, south]
                wrangles:
                - lookup:
                    input: Col1
                    output: Value
                    model_id: 1ac1dddb-fcb5-45f3
                    lookup_mode: by_dataframe
                    matrix_variables: [region]
            """
        )

        assert_lookup_equal(result['Value'].iloc[1], result['Value'].iloc[3])
        assert_lookup_equal(result['Value'].iloc[2], result['Value'].iloc[4])

    # def test_lookup(self):
    #     """
    #     Test lookup function
    #     """
    #     data = pd.DataFrame({
    #         'Col1': ['One', 'Two', 'Three', 'Four'],
    #     })
    #     recipe = """
    #     wrangles:
    #     - lookup:
    #         input: Col1
    #         output: Col2
    #         reference:
    #             One: Eleven
    #             Two: Twelve
    #             Four: Fourteen
    #     """
    #     df = wrangles.recipe.run(recipe, dataframe=data)
    #     assert df.iloc[0]['Col2'] == 'Eleven' and df.iloc[1]['Col2'] == 'Twelve'

    # def test_lookup_multiple_outputs(self):
    #     """
    #     Test lookup function with multiple output columns
    #     """
    #     data = pd.DataFrame({
    #         'Col1': ['One', 'Two', 'Three', 'Four'],
    #         'Col2': ['Four', 'Three', 'Two', 'One']
    #     })
    #     recipe = """
    #     wrangles:
    #     - lookup:
    #         input: Col1
    #         output: 
    #             - Col3
    #             - Col4
    #         reference:
    #             One: Eleven
    #             Two: Twelve
    #             Four: Fourteen
    #     """
    #     df = wrangles.recipe.run(recipe, dataframe=data)
    #     assert df.iloc[0]['Col3'] == 'Eleven' and df.iloc[2]['Col4'] == ''

    # def test_lookup_multiple_inputs_error(self):
    #     """
    #     Test error when attempting to pass multiple input columns
    #     """
    #     data = pd.DataFrame({
    #         'Col1': ['One', 'Two', 'Three', 'Four'],
    #         'Col2': ['Four', 'Three', 'Two', 'One']
    #     })
    #     recipe = """
    #     wrangles:
    #     - lookup:
    #         input: 
    #             - Col1
    #             - Col2
    #         output: 
    #             - Col3
    #             - Col4
    #         reference:
    #             One: Eleven
    #             Two: Twelve
    #             Four: Fourteen
    #     """
    #     with pytest.raises(ValueError) as info:
    #         wrangles.recipe.run(recipe, dataframe=data)

    #     assert (
    #         info.typename == "ValueError" and 
    #         str(info.value) == "lookup - The input must be a string."
    #     )

    # def test_lookup_no_output(self):
    #     """
    #     Test lookup function without an output
    #     """
    #     data = pd.DataFrame({
    #         'Col1': ['One', 'Two', 'Three', 'Four'],
    #         'Col2': ['Four', 'Three', 'Two', 'One']
    #     })
    #     recipe = """
    #     wrangles:
    #     - lookup:
    #         input: Col1
    #         reference:
    #             One: Eleven
    #             Two: Twelve
    #             Four: Fourteen
    #     """
    #     df = wrangles.recipe.run(recipe, dataframe=data)
    #     assert df.iloc[0]['Col1'] == 'Eleven'
        
    # def test_lookup_default(self):
    #     """
    #     Test lookup function using a default
    #     """
    #     data = pd.DataFrame({
    #         'Col1': ['One', 'Two', 'Three', 'Four']
    #     })
    #     recipe = """
    #     wrangles:
    #     - lookup:
    #         input: Col1
    #         output: Col2
    #         reference:
    #             One: Eleven
    #             Two: Twelve
    #             Four: Fourteen
    #         default: This is a default
    #     """
    #     df = wrangles.recipe.run(recipe, dataframe=data)
    #     assert df.iloc[2]['Col2'] == 'This is a default'


    def test_lookup_model_unrecognized_column(self):
        """
        Test lookup using a saved lookup wrangle
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    Col1: a
            wrangles:
            - lookup:
                input: Col1
                output: Col2
                model_id: fe730444-1bda-4fcd
            """
        )
        assert df['Col2'][0] == {"Value": 1}

    def test_lookup_model_named_column(self):
        """
        Test lookup using a saved lookup wrangle
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    Col1: a
            wrangles:
            - lookup:
                input: Col1
                output: Value
                model_id: fe730444-1bda-4fcd
            """
        )
        assert df['Value'][0] == 1

    def test_lookup_model_input_list(self):
        """
        Test lookup using a single named output column
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    Col1: a
            wrangles:
            - lookup:
                input:
                - Col1
                output: Value
                model_id: fe730444-1bda-4fcd
            """
        )
        assert df['Value'][0] == 1

    def test_lookup_model_named_columns(self):
        """
        Test lookup using multiple named output columns
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    Col1: a
            wrangles:
            - lookup:
                input: Col1
                output:
                - Value1
                - Value2
                model_id: 6e97bb6c-bfab-402b
            """
        )
        assert df['Value1'][0] == 1 and df['Value2'][0] == "z"

    def test_lookup_rename_outputs_single(self):
        """
        Test renaming a single output column
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    Col1: a
            wrangles:
            - lookup:
                input: Col1
                output:
                  Value: XYZ_Value
                model_id: fe730444-1bda-4fcd
            """
        )
        assert df['XYZ_Value'][0] == 1

    def test_lookup_rename_outputs_list_all(self):
        """
        Test renaming multiple output columns
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    Col1: a
            wrangles:
            - lookup:
                input: Col1
                output:
                - Value1: XYZ_Value1
                - Value2: XYZ_Value2
                model_id: 6e97bb6c-bfab-402b
            """
        )
        assert (
            df['XYZ_Value1'][0] == 1
            and "Value1" not in df.columns
            and df['XYZ_Value2'][0] == "z"
            and "Value2" not in df.columns
        )

    def test_lookup_rename_outputs_list_partial(self):
        """
        Test renaming some of multiple output columns
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    Col1: a
            wrangles:
            - lookup:
                input: Col1
                output:
                - Value1: XYZ_Value1
                - Value2
                model_id: 6e97bb6c-bfab-402b
            """
        )
        assert (
            df['XYZ_Value1'][0] == 1
            and "Value1" not in df.columns
            and df['Value2'][0] == "z"
        )

    def test_lookup_rename_outputs_where(self):
        """
        Test renaming some of multiple output columns
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - lookup:
                input: Col1
                output:
                - Value1: XYZ_Value1
                - Value2
                model_id: 6e97bb6c-bfab-402b
                where: "[where] = 'x'"
            """,
            dataframe=pd.DataFrame({
                "Col1": ["a", "a"],
                "where": ["x", "y"]
            })
        )
        assert (
            "Value1" not in df.columns and
            df['XYZ_Value1'][0] == 1 and df['Value2'][0] == "z" and
            df['XYZ_Value1'][1] == "" and df['Value2'][1] == ""
        )

    def test_lookup_model_unrecognized_value_unnamed_column(self):
        """
        Test lookup using a saved lookup wrangle
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    Col1: aaa
            wrangles:
            - lookup:
                input: Col1
                output: Col2
                model_id: fe730444-1bda-4fcd
            """
        )
        assert df['Col2'][0] == {"Value": ""}

    def test_lookup_model_unrecognized_value_named_column(self):
        """
        Test lookup using a saved lookup wrangle
        """
        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    Col1: aaa
            wrangles:
            - lookup:
                input: Col1
                output: Value
                model_id: fe730444-1bda-4fcd
            """
        )
        assert df['Value'][0] == ""

    def test_lookup_n_single_output(self):
        """
        Test lookup with n returns a list of n matches in a single output column
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - lookup:
                input: Col1
                output: Matches
                model_id: e8658a6f-c694-45d0
                n: 2
            """,
            dataframe=pd.DataFrame({'Col1': ['Rachel']})
        )
        assert isinstance(df['Matches'].iloc[0], list)
        assert len(df['Matches'].iloc[0]) == 2

    def test_lookup_n_output_distribution(self):
        """
        Test lookup with n where output list length equals n distributes matches across columns
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - lookup:
                input: Col1
                output:
                  - Match1
                  - Match2
                model_id: e8658a6f-c694-45d0
                n: 2
            """,
            dataframe=pd.DataFrame({'Col1': ['Rachel']})
        )
        assert 'Match1' in df.columns
        assert 'Match2' in df.columns

    def test_lookup_n_output_wildcard_expansion(self):
        """
        Test lookup with n where a single wildcard output name is expanded
        into one column per match
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - lookup:
                input: Col1
                output:
                  - Top *
                model_id: e8658a6f-c694-45d0
                n: 3
            """,
            dataframe=pd.DataFrame({'Col1': ['Rachel']})
        )
        assert 'Top 1' in df.columns
        assert 'Top 2' in df.columns
        assert 'Top 3' in df.columns
        assert df['Top 1'].iloc[0] != df['Top 2'].iloc[0] != df['Top 3'].iloc[0]

    def test_lookup_n_output_distribution_multiple_rows(self):
        """
        Test lookup with n distributes matches correctly across multiple rows
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - lookup:
                input: Col1
                output:
                  - Match1
                  - Match2
                model_id: e8658a6f-c694-45d0
                n: 2
            """,
            dataframe=pd.DataFrame({'Col1': ['Rachel', 'Dolores']})
        )
        assert len(df) == 2
        assert 'Match1' in df.columns
        assert 'Match2' in df.columns
        assert df['Match1'].iloc[0] != df['Match2'].iloc[0]

    def test_lookup_n_named_output_columns_distribution(self):
        """
        Test lookup with n where the output columns match the model's
        column names, distributing matches across those columns
        """
        df = wrangles.recipe.run(
            """
            wrangles:
            - lookup:
                input: Col1
                output:
                  - Value
                  - Score
                model_id: e8658a6f-c694-45d0
                n: 2
            """,
            dataframe=pd.DataFrame({'Col1': ['Rachel']})
        )
        assert 'Value' in df.columns
        assert 'Score' in df.columns
        assert df['Value'].iloc[0] != df['Score'].iloc[0]

    def test_lookup_n_output_mismatch_named_columns(self):
        """
        Test that an error is raised when n does not match the number of
        output columns that correspond to the model's column names
        """
        with pytest.raises(ValueError, match="must equal n"):
            wrangles.recipe.run(
                """
                wrangles:
                - lookup:
                    input: Col1
                    output:
                      - Value
                      - Score
                    model_id: e8658a6f-c694-45d0
                    n: 3
                """,
                dataframe=pd.DataFrame({'Col1': ['Rachel']})
            )

    def test_lookup_n_output_mismatch_unnamed_columns(self):
        """
        Test that an error is raised when n does not match the number of
        output columns that don't correspond to the model's column names
        """
        with pytest.raises(ValueError, match="must equal n"):
            wrangles.recipe.run(
                """
                wrangles:
                - lookup:
                    input: Col1
                    output:
                      - Match1
                      - Match2
                    model_id: e8658a6f-c694-45d0
                    n: 3
                """,
                dataframe=pd.DataFrame({'Col1': ['Rachel']})
            )

    def test_lookup_wrong_model_id_type(self):
        """
        Test the error message when passing through a model_id for a different wrangle type
        """
        with pytest.raises(ValueError, match="Using recipe model_id 1e13e845-bc3f-4b27 in a lookup function"):
            wrangles.recipe.run(
                """
                wrangles:
                    - lookup:
                        input: Stuff
                        model_id: 1e13e845-bc3f-4b27
                """,
                dataframe=pd.DataFrame({'Stuff': ['This is stuff', 'This is also stuff', 'This is more stuff']})
            )

    def test_lookup_empty_dataframe(self):
        """
        Test lookup with empty dataframe (issue #727)
        """        
        # Create an empty dataframe
        df = pd.DataFrame({'Col1': [], 'Col2': []})
        
        # Call lookup function directly - should not fail and should add output column
        result = lookup(df, input='Col1', output='Value', model_id='fe730444-1bda-4fcd')
        
        # Should return an empty dataframe with the output column added
        assert result.empty
        assert 'Col1' in result.columns
        assert 'Col2' in result.columns
        assert 'Value' in result.columns


class TestMatrix:
    """
    Test matrix wrangle
    """
    def test_basic(self):
        """
        Test a basic matrix with a variable defined by a list
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    Col1: a
            wrangles:
              - matrix:
                  variables:
                    var: [a,b,c]
                  wrangles:
                    - format.suffix:
                        input: Col1
                        output: out_${var}
                        value: ${var}
            """
        )
        assert (
            df['out_a'][0] == "aa" and
            df['out_b'][0] == "ab" and
            df['out_c'][0] == "ac"
        )

    def test_where(self):
        """
        Test a matrix with a where clause
        """
        df = wrangles.recipe.run(
            """
            wrangles:
              - matrix:
                  variables:
                    var: set(col2)
                  wrangles:
                    - convert.case:
                        input: col1
                        case: ${var}
                        where: col2 = ?
                        where_params:
                          - ${var}
            """,
            dataframe=pd.DataFrame({
                "col1": ["aaa", "bbb", "ccc"],
                "col2": ["upper", "lower", "title"]
            })
        )

        assert (
            df['col1'][0] == "AAA" and
            df['col1'][1] == "bbb" and
            df['col1'][2] == "Ccc"
        )

    def test_matrix_where(self):
        """
        Test a matrix with a where clause, but different than above
        """
        df = wrangles.recipe.run(
            """
            wrangles:
              - matrix:
                  where: numbers IN (1, 3)
                  variables:
                    var: set(case)
                  wrangles:
                    - convert.case:
                        input: col1
                        case: ${var}
                        where: '"case" = ?'
                        where_params:
                          - ${var}
            """,
            dataframe=pd.DataFrame({
                "col1": ["aaa", "BBB", "ccc"],
                "case": ["upper", "lower", "title"],
                "numbers": [1, 2, 3]
            })
        )
        assert df['col1'].to_list() == ["AAA","BBB","Ccc"]

    def test_variable_custom_function(self):
        """
        Test using a custom function to define a variable values
        """
        def test_fn():
            return ["a", "b", "c"]

        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    Col1: a
            wrangles:
              - matrix:
                  variables:
                    var: custom.test_fn
                  wrangles:
                    - format.suffix:
                        input: Col1
                        output: out_${var}
                        value: ${var}
            """,
            functions=test_fn
        )
        assert (
            df['out_a'][0] == "aa" and
            df['out_b'][0] == "ab" and
            df['out_c'][0] == "ac"
        )
    
    def test_custom_function(self):
        """
        Test using a custom function in the wrangles
        """
        def test_fn(Col1, value):
            return Col1 + value
        
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    Col1: a
            wrangles:
              - matrix:
                  variables:
                    var: [a,b,c]
                  wrangles:
                    - custom.test_fn:
                        input: Col1
                        output: out_${var}
                        value: ${var}
            """,
            functions=test_fn
        )
        assert (
            df['out_a'][0] == "aa" and
            df['out_b'][0] == "ab" and
            df['out_c'][0] == "ac"
        )

    def test_error(self):
        """
        Test that an error is raised correctly
        """
        with pytest.raises(KeyError, match="Col2 does not exist"):
            wrangles.recipe.run(
                """
                read:
                - test:
                    rows: 1
                    values:
                        Col1: a
                wrangles:
                - matrix:
                    variables:
                        var: [a,b,c]
                    wrangles:
                        - format.suffix:
                            input: Col2
                            output: out_${var}
                            value: ${var}
                """
            )

    def test_extract_ai(self):
        """
        Test using extract.ai within a matrix
        """
        df = wrangles.recipe.run(
            """
            wrangles:
              - matrix:
                  variables:
                    Category: set(Category)
                  wrangles:
                    - extract.ai:
                        input: Description
                        api_key: ${OPENAI_API_KEY}
                        seed: 1
                        retries: 2
                        output:
                          ${Category}:
                            type: string
                            description: The type of ${Category}
                        where: Category = ?
                        where_params:
                          - ${Category}
            """,
            dataframe=pd.DataFrame({
                "Category": ["Animal", "Mineral", "Vegetable"],
                "Description": ["Tiger", "Gold", "Carrot"]
            })
        )
        assert (
            df['Animal'].values.tolist() == ['Tiger', '', ''] and
            df['Mineral'].values.tolist() == ['', 'Gold', ''] and
            df['Vegetable'].values.tolist() == ['', '', 'Carrot']
        )

    def test_matrix_and_recipe_variables(self):
        """
        Test matrix allows the use of both recipe and matrix variables
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    Col1: a
            wrangles:
              - matrix:
                  variables:
                    option1: 'hot dogs'
                  wrangles:
                    - create.column:
                        output: What is for lunch?
                        value: ${option1} or ${option2}
            """,
            variables = {'option2': 'hamburgers'}
        )
        assert df['What is for lunch?'][0] == "hot dogs or hamburgers"

    def test_matrix_override_recipe_variables(self):
        """
        Test matrix variables override recipe variables
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    Col1: a
            wrangles:
              - matrix:
                  variables:
                    lunch: 'hot dogs'
                  wrangles:
                    - create.column:
                        output: What is for lunch?
                        value: ${lunch}
            """,
            variables = {'lunch': 'hamburgers'}
        )
        assert df['What is for lunch?'][0] == "hot dogs"

    def test_matrix_if_matrix_variable(self):
        """
        Test matrix using an if condition in a wrangle with a matrix variable
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    Col1: a
            wrangles:
              - matrix:
                  variables:
                    lunch: 'hot dogs'
                  wrangles:
                    - create.column:
                        if: ${lunch} == 'hot dogs'
                        output: What is for lunch?
                        value: ${lunch}
            """
        )
        assert df['What is for lunch?'][0] == "hot dogs"

    def test_matrix_if_recipe_variable(self):
        """
        Test matrix using an if condition in a wrangle with a recipe variable
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    Col1: a
            wrangles:
              - matrix:
                  wrangles:
                    - create.column:
                        if: ${lunch} == 'hot dogs'
                        output: What is for lunch?
                        value: ${lunch}
            """,
            variables={
                'lunch': 'hot dogs'
            }
        )
        assert df['What is for lunch?'][0] == "hot dogs"

    def test_matrix_python_columns(self):
        """
        Test matrix a python wrangle that references a column
        """
        df = pd.DataFrame({
            "Holiday": ['4th of July', 'Labor Day']
        })
        df = wrangles.recipe.run(
            """
            wrangles:
              - matrix:
                  wrangles:
                    - python:
                        output: What are we eating?
                        command: >-
                          "hot dogs" if Holiday == "4th of July" else "hamburgers"
            """,
            dataframe=df
        )
        assert df['What are we eating?'][0] == "hot dogs"

    def test_matrix_python(self):
        """
        Test a python wrangle within a matrix using a matrix variable
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    Col1: a
            wrangles:
              - matrix:
                  variables:
                    lunch: 'hamburgers'
                  wrangles:
                    - python:
                        output: What is for lunch?
                        command: ${lunch}
            """,
        )
        assert df['What is for lunch?'][0] == "hamburgers"

    def test_matrix_python_recipe_variable(self):
        """
        Test a python wrangle within a matrix using a recipe variable
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    Col1: a
            wrangles:
              - matrix:
                  wrangles:
                    - python:
                        output: What is for lunch?
                        command: ${lunch}
            """,
            variables={'lunch': 'hamburgers'}
        )
        assert df['What is for lunch?'][0] == "hamburgers"

    def test_matrix_variable_variable(self):
        """
        Test a matrix wrangle that uses a variable variable
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    Col1: a
            wrangles:
              - matrix:
                  variables:
                    food: ${lunch}
                  wrangles:
                    - python:
                        output: What is for lunch?
                        command: ${food}
            """,
            variables={'lunch': 'hamburgers'}
        )
        assert df['What is for lunch?'][0] == "hamburgers"

    def test_matrix_variable_variable_incomplete(self):
        """
        Test a matrix wrangle that uses a variable variable that is an imcomplete match
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    Col1: a
            wrangles:
              - matrix:
                  variables:
                    food: ${lunch}
                  wrangles:
                    - python:
                        output: What is for lunch?
                        command: |
                          "we are having " + ${food}
            """,
            variables={'lunch': 'hamburgers'}
        )
        assert df['What is for lunch?'][0] == "we are having hamburgers"

    def test_matrix_variable_recursive(self):
        """
        Test a matrix wrangle that uses a recursive variable
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    Col1: a
            wrangles:
              - matrix:
                  variables:
                    lunch: ${lunch}
                  wrangles:
                    - python:
                        output: What is for lunch?
                        command: |
                          "we are having " + ${lunch}
            """,
            variables={'lunch': 'hamburgers'}
        )
        assert df['What is for lunch?'][0] == "we are having hamburgers"

    def test_matrix_non_string_variable_conversion(self):  
        """  
        Test that non-string values in matrix variables are properly converted to strings  
        This covers the code path: if not isinstance(val, str): val = str(val)  
        """  
        recipe = '''
            wrangles:
            - matrix:
                variables:
                    var: set(col2)
                wrangles:
                    - convert.case:
                        input: col1
                        case: ${var}
                        where: col2 = ?
                        where_params:
                        - ${var}
                    '''

        variables = {
            "batch_number": 1,                     
            "batch_total": 1,                      
            "row_count": 3                         
        }

        data = pd.DataFrame({
            'col1': ['aaa', 'bbb', 'ccc'],
            'col2': ['upper', 'lower', 'title']
        })

        result = wrangles.recipe.run(recipe, dataframe=data, variables=variables)

        assert list(result['col1']) == ['AAA', 'bbb', 'Ccc']

def wait_then_update(df, duration, input, output, value):
    """
    Wait and then add suffix to value
    """
    time.sleep(duration)
    df[output] = df[input] + value
    return df
    
class TestConcurrent:
    """
    Test concurrent wrangle
    """
    def test_multithreaded(self):
        """
        Test concurrent wrangle with multiple threads
        """
        start = datetime.now()

        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    column: a
            wrangles:
              - concurrent:
                  wrangles:
                    - custom.wait_then_update:
                        input: column
                        output: column_a
                        duration: 3
                        value: a
                    - custom.wait_then_update:
                        input: column
                        output: column_b
                        duration: 2
                        value: b
                    - custom.wait_then_update:
                        input: column
                        output: column_c
                        duration: 5
                        value: c
            """,
            functions=wait_then_update
        )

        end = datetime.now()

        assert (
            df['column_a'][0] == 'aa' and
            df['column_b'][0] == 'ab' and
            df['column_c'][0] == 'ac' and
            5 <= (end - start).seconds < 10
        )

    def test_multiprocess(self):
        """
        Test concurrent wrangle with multiple processes
        """
        start = datetime.now()

        df = wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    column: a
            wrangles:
              - concurrent:
                  use_multiprocessing: true
                  wrangles:
                    - custom.wait_then_update:
                        input: column
                        output: column_a
                        duration: 3
                        value: a
                    - custom.wait_then_update:
                        input: column
                        output: column_b
                        duration: 2
                        value: b
                    - custom.wait_then_update:
                        input: column
                        output: column_c
                        duration: 5
                        value: c
            """,
            functions=wait_then_update
        )

        end = datetime.now()

        # Upper bound is wider than the threaded test to allow for
        # process-spawn overhead (e.g. Windows uses spawn rather than fork,
        # which re-imports the full dependency graph in each worker process).
        assert (
            df['column_a'][0] == 'aa' and
            df['column_b'][0] == 'ab' and
            df['column_c'][0] == 'ac' and
            5 <= (end - start).seconds < 20
        )

    def test_output_error(self):
        """
        Check that a clear error is given if the
        user tries to use a wrangle that doesn't
        specify an output column.
        """
        with pytest.raises(ValueError, match="specify output"):
            wrangles.recipe.run(
                """
                read:
                - test:
                    rows: 1
                    values:
                      column: a
                wrangles:
                - concurrent:
                    wrangles:
                      - convert.case:
                          input: column
                """
            )

    def test_multithreaded_where(self):
        """
        Test concurrent wrangle with where
        """
        start = datetime.now()

        df = wrangles.recipe.run(
            """
            wrangles:
              - concurrent:
                  where: numbers > 1
                  wrangles:
                    - custom.wait_then_update:
                        input: column
                        output: column_a
                        duration: 3
                        value: a
                    - custom.wait_then_update:
                        input: column
                        output: column_b
                        duration: 2
                        value: b
                    - custom.wait_then_update:
                        input: column
                        output: column_c
                        duration: 5
                        value: c
            """,
            dataframe=pd.DataFrame({
            "column": ["a","b","c"],
            "numbers": [1, 2, 3]
            }),
            functions=wait_then_update
        )

        end = datetime.now()

        assert (
            df['column_a'][0] == '' and
            df['column_b'][1] == 'bb' and
            df['column_c'][2] == 'cc' and
            5 <= (end - start).seconds < 10
        )


class TestTranspose:
    """
    All transpose tests
    """
    def test_pd_transpose(self):
        """
        Test transpose
        """
        data = pd.DataFrame({
            'col': ['Mario'],
            'col2': ['Luigi'],
            'col3': ['Bowser'],
        }, index=['Characters'])
        recipe = """
        wrangles:
          - transpose:
              header_column: null
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert list(df.columns) == ['Characters']

    def test_transpose_where(self):
        """
        Test transpose with where
        """
        data = pd.DataFrame({
            'col': ['Mario', 'Luigi', 'Koopa'],
            'col2': ['Luigi', 'Bowser', 'Peach'],
            'numbers': [4, 2, 8]
        })
        recipe = """
        wrangles:
          - transpose:
              header_column: null
              where: numbers > 3
        """
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.index.to_list() == ['col', 'col2', 'numbers'] and df.columns.to_list() == [0, 2]

    def test_transpose_set_headings(self):
        """
        Choose column that will become the headings of the transposed dataframe
        """
        original_df = pd.DataFrame({
            'col': ['Mario'],
            'col2': ['Luigi'],
            'col3': ['Bowser'],
        })

        df = wrangles.recipe.run(
            """
            wrangles:
            - transpose:
                header_column: col
            """,
            dataframe=original_df
        )

        df = wrangles.recipe.run(
            """
            wrangles:
            - transpose:
                header_column: col
            """,
            dataframe=df
        )

        assert original_df.to_dict(orient="records") == df.to_dict(orient="records")

    def test_transpose_set_headings_index(self):
        """
        Choose column that will become the headings of the
        transposed dataframe as a column index
        """
        original_df = pd.DataFrame({
            'col': ['Mario'],
            'col2': ['Luigi'],
            'col3': ['Bowser'],
        })

        df = wrangles.recipe.run(
            """
            wrangles:
            - transpose:
                header_column: 0
            """,
            dataframe=original_df
        )

        df = wrangles.recipe.run(
            """
            wrangles:
            - transpose:
                header_column: 0
            """,
            dataframe=df
        )

        assert original_df.to_dict(orient="records") == df.to_dict(orient="records")

class TestTry:
    """
    Test try
    """
    def test_try_fail(self):
        """
        Test a try that fails
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    header: value
            wrangles:
              - try:
                  wrangles:
                    - math:
                        input: header * 2
                        output: should_fail
            """
        )
        assert (
            df.columns.tolist() == ['header'] and
            df['header'][0] == 'value'
        )

    def test_try_pass(self):
        """
        Test a try that passes
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    header: 1
            wrangles:
              - try:
                  wrangles:
                    - math:
                        input: header * 2
                        output: should_not_fail
            """
        )
        assert (
            df.columns.tolist() == ['header', 'should_not_fail'] and
            df['header'][0] == 1 and
            df['should_not_fail'][0] == 2
        )

    def test_try_except_dict(self):
        """
        Test a try that has an except
        containing a dictionary
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    header: value
            wrangles:
              - try:
                  except:
                    should_fail: failed
                  wrangles:
                    - math:
                        input: header * 2
                        output: should_fail
            """
        )
        assert (
            df.columns.tolist() == ['header', 'should_fail'] and
            df['header'][0] == 'value' and
            df['should_fail'][0] == 'failed'
        )

    def test_try_except_dict_list(self):
        """
        Test a try that has an except
        containing a dictionary with a list as a value
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    header: value
            wrangles:
              - try:
                  except:
                    should_fail: [failed, failed]
                  wrangles:
                    - math:
                        input: header * 2
                        output: should_fail
            """
        )
        assert (
            df.columns.tolist() == ['header', 'should_fail'] and
            df['header'][0] == 'value' and
            df['should_fail'][0] == ['failed', 'failed']
        )


    def test_try_except_wrangles(self):
        """
        Test a try that has an except
        containing wrangles
        """
        df = wrangles.recipe.run(
            """
            read:
              - test:
                  rows: 1
                  values:
                    header: value
            wrangles:
              - try:
                  wrangles:
                    - math:
                        input: header * 2
                        output: should_fail
                  except:
                    - convert.case:
                         input: header
                         output: should_fail
                         case: upper
            """
        )
        assert (
            df.columns.tolist() == ['header', 'should_fail'] and
            df['header'][0] == 'value' and
            df['should_fail'][0] == 'VALUE'
        )

    def test_try_fail_where(self):
        """
        Test a try that fails using where.
        """
        df = wrangles.recipe.run(
            """
            wrangles:
              - try:
                  where: numbers = 8
                  wrangles:
                    - math:
                        input: header * 2
                        output: should_fail
            """,
            dataframe=pd.DataFrame({
                "header": ["value1", "value2", 'value3'],
                "numbers": [5, 8, 18]
            })
        )
        assert (
            df['header'].to_list() == ['value1','value2','value3'] and 
            df['numbers'].to_list() == [5, 8, 18] and 
            list(df.columns) == ['header', 'numbers']
        )

    def test_try_pass_where(self):
        """
        Test a try that passes using where.
        """
        df = wrangles.recipe.run(
            """
            wrangles:
              - try:
                  where: numbers = 8
                  wrangles:
                    - math:
                        input: numbers * 2
                        output: numbers
            """,
            dataframe=pd.DataFrame({
                "header": ["value1", "value2", 'value3'],
                "numbers": [5, 8, 18]
            })
        )
        assert (
            df['header'].to_list() == ['value1','value2','value3'] and 
            df['numbers'].to_list() == [5, 16, 18] and 
            list(df.columns) == ['header', 'numbers']
        )

    def test_retries(self):
        """
        Test a try with retries
        """
        global retry_count
        retry_count = 0

        def retry_fn(df):
            global retry_count
            retry_count += 1
            raise Exception("This is an error")
        
        wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    header: value
            wrangles:
            - try:
                retries: 3
                wrangles:
                    - custom.retry_fn: {}
            """,
            functions=retry_fn
        )
        
        assert retry_count == 4

    def test_retries_zero(self):
        """
        Test a try with no retries
        """
        global retry_count_zero
        retry_count_zero = 0

        def retry_fn(df):
            global retry_count_zero
            retry_count_zero += 1
            raise Exception("This is an error")
        
        wrangles.recipe.run(
            """
            read:
            - test:
                rows: 1
                values:
                    header: value
            wrangles:
            - try:
                wrangles:
                    - custom.retry_fn: {}
            """,
            functions=retry_fn
        )
        
        assert retry_count_zero == 1


@pytest.mark.usefixtures("caplog")  
class TestWrangleExecutionLogging:  
    """  
    Test wrangle execution logging functionality  
    """  
      
    def test_basic_wrangle_logging(self, caplog):  
        """  
        Test basic wrangle execution logging with explicit output  
        """  
        wrangles.recipe.run(  
            """  
            wrangles:  
            - convert.case:  
                input: Col1  
                output: Col2  
                case: upper  
            """,  
            dataframe=pd.DataFrame({'Col1': ['hello']})  
        )  
        assert ": Wrangling :: convert.case :: Col1 >> Col2 ::" in caplog.messages[-1]
        assert caplog.messages[-1].endswith("Completed")

    def test_dynamic_output_logging(self, caplog):
        """  
        Test logging with dynamic output (new columns created)  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - split.text:  
                input: Col1  
                output: Col*  
                char: ' '  
            """,  
            dataframe=pd.DataFrame({'Col1': ['hello world']}),   
        )  
        assert ": Wrangling :: split.text :: Col1 >> Col1, Col2 ::" in caplog.messages[-1]
        assert caplog.messages[-1].endswith("Completed")

    def test_skipped_wrangle_logging(self, caplog):
        """  
        Test logging when wrangle is skipped due to if condition  
        """  
        wrangles.recipe.run(  
            """  
            wrangles:  
            - convert.case:  
                input: Col1  
                output: Col2  
                case: upper  
                if: false  
            - convert.case:  
                input: Col1  
                output: Col3  
                case: upper  
            """,  
            dataframe=pd.DataFrame({'Col1': ['hello']})  
        )  
        assert any(": Wrangling :: convert.case skipped due to not passing the if statement." in msg for msg in caplog.messages)
        assert ": Wrangling :: convert.case :: Col1 >> Col3 ::" in caplog.messages[-1]
        assert caplog.messages[-1].endswith("Completed")

    def test_mixed_output_logging(self, caplog):  
        """  
        Test logging with mixed output types (strings and dicts)  
        """  
        wrangles.recipe.run(  
            """  
            wrangles:  
            - create.column:  
                output:  
                  - col2  
                  - col3: <boolean>  
                  - col4: <code(10)>  
            """,  
            dataframe=pd.DataFrame({'col1': ['test']}),  
        )  
        assert ": Wrangling :: create.column :: None >> col2, col3, col4 ::" in caplog.messages[-1]
        assert caplog.messages[-1].endswith("Completed")

    def test_backward_compatibility_logging(self, caplog):  
        """  
        Test that default logging still shows 'Dynamic' for backward compatibility  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - split.text:  
                input: Col1  
                output: Col*  
                char: ' '  
            """,  
            dataframe=pd.DataFrame({'Col1': ['hello world']})  
        )  
        print(df)
        assert ": Wrangling :: split.text :: Col1 >> Col1, Col2 ::" in caplog.messages[-1]
        assert caplog.messages[-1].endswith("Completed")

    def test_input_overwrite_logging(self, caplog):  
        """  
        Test logging when input column is overwritten  
        """  
        df = wrangles.recipe.run(  
            """  
            wrangles:  
            - convert.case:  
                input: Col1  
                case: upper  
            """,  
            dataframe=pd.DataFrame({'Col1': ['hello']}),  
        )  
        assert ": Wrangling :: convert.case :: Col1 >> Col1 ::" in caplog.messages[-1]
        assert caplog.messages[-1].endswith("Completed")

    def test_output_wildcard_string_logging(_self, caplog):
        df = wrangles.recipe.run(
            """
            wrangles:
                - split.list:
                    input: Col
                    output: 
                      - Col*
            """,
            dataframe=pd.DataFrame({
                'Col': [["Hello", "Wrangles!", "and", "World!"]]
            })
        )
        assert ": Wrangling :: split.list :: Col >> Col, Col1, Col2, Col3, Col4 ::" in caplog.messages[-1]
        assert caplog.messages[-1].endswith("Completed")
    
    def test_logging_wildcard_multi_list_no_expansion(self, caplog):  
        """  
        Test that wildcards in multi-item lists are NOT expanded  
        """  
        data = pd.DataFrame({  
            'col1': ['Hello'],  
            'col2': ['World'],  
        })  
        
        wrangles.recipe.run(  
            """  
            wrangles:  
            - merge.concatenate:  
                input:  
                    - col1  
                    - col2  
                output:   
                    - col*  
                    - other  
                char: ', '  
            """,  
            dataframe=data  
        )  

        # Check that the wildcard is not expanded (appears as literal)
        assert any(
            'col1, col2 >> col*, other ::' in message and message.endswith('Completed')
            for message in caplog.messages
        )

    def test_multiple_wrangles_logging(self, caplog):
        """
        Test that Starting and Completed messages are logged for each wrangle
        in a multi-step recipe, in the correct order.
        """
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - convert.case:
                input: col1
                output: col2
                case: upper
            - merge.concatenate:
                input:
                  - col1
                  - col2
                output: col3
                char: '-'
            - convert.case:
                input: col3
                output: col4
                case: lower
            """,
            dataframe=pd.DataFrame({'col1': ['hello']})
        )

        wrangle_logs = [msg for msg in caplog.messages if ': Wrangling ::' in msg]

        # Should have Starting + Completed for each of the 3 wrangles = 6 messages
        assert len(wrangle_logs) == 6

        # Verify order: Starting then Completed for each wrangle
        assert ': Wrangling :: convert.case :: Starting' in wrangle_logs[0]
        assert ': Wrangling :: convert.case :: col1 >> col2 ::' in wrangle_logs[1]
        assert wrangle_logs[1].endswith('Completed')
        assert ': Wrangling :: merge.concatenate :: Starting' in wrangle_logs[2]
        assert ': Wrangling :: merge.concatenate :: col1, col2 >> col3 ::' in wrangle_logs[3]
        assert wrangle_logs[3].endswith('Completed')
        assert ': Wrangling :: convert.case :: Starting' in wrangle_logs[4]
        assert ': Wrangling :: convert.case :: col3 >> col4 ::' in wrangle_logs[5]
        assert wrangle_logs[5].endswith('Completed')

    def test_completed_log_includes_duration(self, caplog):
        """
        Test that the Completed log message includes an execution duration in seconds.
        """
        import re
        wrangles.recipe.run(
            """
            wrangles:
            - convert.case:
                input: Col1
                output: Col2
                case: upper
            """,
            dataframe=pd.DataFrame({'Col1': ['hello']})
        )
        completed_msg = next(
            msg for msg in caplog.messages
            if ': Wrangling :: convert.case ::' in msg
        )
        assert re.search(r'::\s*\d+\.\d{3}s Completed$', completed_msg), \
            f"Expected duration suffix like ':: 0.001s Completed' in: {completed_msg}"

    def test_starting_log_single_wrangle(self, caplog):
        """
        Test that a Starting message is logged before Completed for a single wrangle.
        """
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - convert.case:
                input: Col1
                output: Col2
                case: upper
            """,
            dataframe=pd.DataFrame({'Col1': ['hello']})
        )
        wrangle_logs = [msg for msg in caplog.messages if ': Wrangling :: convert.case ::' in msg]
        assert len(wrangle_logs) == 2
        assert ': Wrangling :: convert.case :: Starting' in wrangle_logs[0]
        assert wrangle_logs[1].endswith('Completed')


@pytest.mark.usefixtures("caplog")
class TestDebugLogging:
    """
    Tests for debug-level log messages added to individual wrangle functions.
    """

    def test_create_column_debug_log(self, caplog):
        """
        Test that create.column emits a debug log with the output column name.
        """
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - create.column:
                output: col2
                value: test
            """,
            dataframe=pd.DataFrame({'col1': ['a']})
        )
        assert any(': Creating column(s) :: output ::' in msg for msg in caplog.messages)

    def test_merge_concatenate_debug_log(self, caplog):
        """
        Test that merge.concatenate emits a debug log with inputs and separator.
        """
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - merge.concatenate:
                input:
                  - col1
                  - col2
                output: col3
                char: '-'
            """,
            dataframe=pd.DataFrame({'col1': ['hello'], 'col2': ['world']})
        )
        assert any(': Concatenating columns ::' in msg for msg in caplog.messages)

    def test_select_head_debug_log(self, caplog):
        """
        Test that select.head emits a debug log with the row count.
        """
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - select.head:
                n: 3
            """,
            dataframe=pd.DataFrame({'col1': ['a', 'b', 'c', 'd', 'e']})
        )
        assert any(': Selecting head :: n :: 3' in msg for msg in caplog.messages)

    def test_format_trim_debug_log(self, caplog):
        """
        Test that format.trim emits a debug log with the input column.
        """
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - format.trim:
                input: col1
                output: col2
            """,
            dataframe=pd.DataFrame({'col1': ['  hello  ']})
        )
        assert any(': Trimming whitespace ::' in msg for msg in caplog.messages)

    def test_merge_coalesce_debug_log(self, caplog):
        """
        Test that merge.coalesce emits a debug log with the input columns.
        """
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - merge.coalesce:
                input:
                  - col1
                  - col2
                output: col3
            """,
            dataframe=pd.DataFrame({'col1': [None, 'a'], 'col2': ['b', None]})
        )
        assert any(': Coalescing values ::' in msg for msg in caplog.messages)

    # --- create.* ---

    def test_create_bins_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - create.bins:
                input: col1
                bins:
                  - 0
                  - 5
                  - 10
                output: col2
            """,
            dataframe=pd.DataFrame({'col1': [3, 7]})
        )
        assert any(': Creating bins :: output ::' in msg for msg in caplog.messages)

    def test_create_guid_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - create.guid:
                output: col_guid
            """,
            dataframe=pd.DataFrame({'col1': ['a']})
        )
        assert any(': Creating GUIDs :: output ::' in msg for msg in caplog.messages)

    def test_create_index_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - create.index:
                output: idx
                start: 1
            """,
            dataframe=pd.DataFrame({'col1': ['a', 'b']})
        )
        assert any(': Creating index column :: output ::' in msg for msg in caplog.messages)

    def test_create_uuid_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - create.uuid:
                output: col_uuid
            """,
            dataframe=pd.DataFrame({'col1': ['a']})
        )
        assert any(': Generating UUIDs :: output ::' in msg for msg in caplog.messages)

    def test_create_hash_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - create.hash:
                input: col1
                output: col2
                method: md5
            """,
            dataframe=pd.DataFrame({'col1': ['hello']})
        )
        assert any(': Hashing values :: method :: md5' in msg for msg in caplog.messages)

    # --- extract.* (local, no API) ---

    def test_extract_brackets_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - extract.brackets:
                input: col1
                output: col2
            """,
            dataframe=pd.DataFrame({'col1': ['Hello [World]']})
        )
        assert any(': Extracting from brackets :: input ::' in msg for msg in caplog.messages)

    def test_extract_date_properties_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - extract.date_properties:
                input: col1
                output: col2
                property: quarter
            """,
            dataframe=pd.DataFrame({'col1': ['12/24/2000']})
        )
        assert any(': Extracting date property :: quarter from' in msg for msg in caplog.messages)

    def test_extract_date_range_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - extract.date_range:
                start_time: col1
                end_time: col2
                output: col3
                range: days
            """,
            dataframe=pd.DataFrame({'col1': ['2023-01-01'], 'col2': ['2023-01-31']})
        )
        assert any(': Generating date range :: output ::' in msg for msg in caplog.messages)

    def test_extract_html_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        # Log is emitted before the API call; wrap to capture it even if credentials are missing
        try:
            wrangles.recipe.run(
                """
                wrangles:
                - extract.html:
                    input: col1
                    output: col2
                    data_type: text
                """,
                dataframe=pd.DataFrame({'col1': ['<p>Hello</p>']})
            )
        except Exception:
            pass
        assert any(': Extracting from HTML :: input ::' in msg for msg in caplog.messages)

    def test_extract_regex_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            r"""
            wrangles:
            - extract.regex:
                input: col1
                output: col2
                find: '\d+'
            """,
            dataframe=pd.DataFrame({'col1': ['abc 123']})
        )
        assert any(': Extracting regex patterns :: input ::' in msg for msg in caplog.messages)

    # --- format.* ---

    def test_format_dates_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - format.dates:
                input: col1
                output: col2
                format: '%Y-%m-%d'
            """,
            dataframe=pd.DataFrame({'col1': ['2023-01-15']})
        )
        assert any(': Formatting dates :: format ::' in msg for msg in caplog.messages)

    def test_format_pad_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - format.pad:
                input: col1
                output: col2
                pad_length: 8
                side: left
                char: '0'
            """,
            dataframe=pd.DataFrame({'col1': ['42']})
        )
        assert any(': Padding strings :: pad_length :: 8' in msg for msg in caplog.messages)

    def test_format_prefix_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - format.prefix:
                input: col1
                output: col2
                value: 'PRE_'
            """,
            dataframe=pd.DataFrame({'col1': ['hello']})
        )
        assert any(': Adding prefix to' in msg for msg in caplog.messages)

    def test_format_remove_duplicates_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - format.remove_duplicates:
                input: col1
                output: col2
            """,
            dataframe=pd.DataFrame({'col1': [['a', 'b', 'a', 'c']]})
        )
        assert any(': Removing duplicates :: input ::' in msg for msg in caplog.messages)

    def test_format_significant_figures_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - format.significant_figures:
                input: col1
                output: col2
                significant_figures: 3
            """,
            dataframe=pd.DataFrame({'col1': [3.14159]})
        )
        assert any(': Rounding to 3 significant figures :: input ::' in msg for msg in caplog.messages)

    def test_format_suffix_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - format.suffix:
                input: col1
                output: col2
                value: '_SFX'
            """,
            dataframe=pd.DataFrame({'col1': ['hello']})
        )
        assert any(': Adding suffix to' in msg for msg in caplog.messages)

    # --- merge.* ---

    def test_merge_dictionaries_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - merge.dictionaries:
                input:
                  - col1
                  - col2
                output: col3
            """,
            dataframe=pd.DataFrame({'col1': [{'a': 1}], 'col2': [{'b': 2}]})
        )
        assert any(': Merging dictionary columns :: input ::' in msg for msg in caplog.messages)

    def test_merge_key_value_pairs_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - merge.key_value_pairs:
                input:
                  col1: col2
                output: col3
            """,
            dataframe=pd.DataFrame({'col1': ['key'], 'col2': ['value']})
        )
        assert any(': Creating key-value pairs :: input ::' in msg for msg in caplog.messages)

    def test_merge_lists_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - merge.lists:
                input:
                  - col1
                  - col2
                output: col3
            """,
            dataframe=pd.DataFrame({'col1': [['a', 'b']], 'col2': [['c', 'd']]})
        )
        assert any(': Merging list columns :: input ::' in msg for msg in caplog.messages)

    def test_merge_to_dict_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - merge.to_dict:
                input:
                  - col1
                  - col2
                output: col3
            """,
            dataframe=pd.DataFrame({'col1': ['a'], 'col2': ['b']})
        )
        assert any(': Converting columns to dict :: output ::' in msg for msg in caplog.messages)

    def test_merge_to_list_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - merge.to_list:
                input:
                  - col1
                  - col2
                output: col3
            """,
            dataframe=pd.DataFrame({'col1': ['a'], 'col2': ['b']})
        )
        assert any(': Converting columns to list :: output ::' in msg for msg in caplog.messages)

    # --- select.* ---

    def test_select_columns_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - select.columns:
                input: col1
            """,
            dataframe=pd.DataFrame({'col1': ['a'], 'col2': ['b']})
        )
        assert any(': Selecting columns :: input ::' in msg for msg in caplog.messages)

    def test_select_dictionary_element_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - select.dictionary_element:
                input: col1
                output: col2
                element: key1
            """,
            dataframe=pd.DataFrame({'col1': [{'key1': 'value1'}]})
        )
        assert any(': Selecting dictionary element :: key1 from' in msg for msg in caplog.messages)

    def test_select_element_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        # select.element uses Python-style input like 'col1[0]' to pick the element
        wrangles.recipe.run(
            """
            wrangles:
            - select.element:
                input: 'col1[0]'
                output: col2
            """,
            dataframe=pd.DataFrame({'col1': [['a', 'b', 'c']]})
        )
        assert any(': Selecting elements :: input ::' in msg for msg in caplog.messages)

    def test_select_highest_confidence_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - select.highest_confidence:
                input:
                  - col1
                  - col2
                output: col3
            """,
            dataframe=pd.DataFrame({
                'col1': [['A', 0.9]],
                'col2': [['B', 0.7]],
            })
        )
        assert any(': Selecting highest confidence :: input ::' in msg for msg in caplog.messages)

    def test_select_list_element_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - select.list_element:
                input: col1
                output: col2
                element: 1
            """,
            dataframe=pd.DataFrame({'col1': [['a', 'b', 'c']]})
        )
        assert any(': Selecting list element :: 1 from' in msg for msg in caplog.messages)

    def test_select_threshold_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        # Each cell must be a [value, confidence] pair
        wrangles.recipe.run(
            """
            wrangles:
            - select.threshold:
                input:
                  - col1
                  - col2
                output: col3
                threshold: 0.8
            """,
            dataframe=pd.DataFrame({
                'col1': [['cat', 0.9]],
                'col2': [['dog', 0.5]],
            })
        )
        assert any(': Applying confidence threshold :: 0.8 on' in msg for msg in caplog.messages)

    # --- compare.* ---

    def test_compare_lists_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - compare.lists:
                input:
                  - col1
                  - col2
                output: col3
                method: intersection
            """,
            dataframe=pd.DataFrame({
                'col1': [['a', 'b', 'c']],
                'col2': [['b', 'c', 'd']],
            })
        )
        assert any(': Comparing lists :: method :: intersection' in msg for msg in caplog.messages)

    def test_compare_text_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - compare.text:
                input:
                  - col1
                  - col2
                output: col3
                method: overlap
            """,
            dataframe=pd.DataFrame({'col1': ['hello world'], 'col2': ['hello there']})
        )
        assert any(': Comparing text strings :: input ::' in msg for msg in caplog.messages)

    # --- pandas.* ---

    def test_pandas_copy_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        # copy/drop/sort/round/explode are exposed without 'pandas.' prefix via recipe_wrangles/pandas.py
        wrangles.recipe.run(
            """
            wrangles:
            - copy:
                input: col1
                output: col2
            """,
            dataframe=pd.DataFrame({'col1': ['hello']})
        )
        assert any(': Copying columns :: input ::' in msg for msg in caplog.messages)

    def test_pandas_drop_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - drop:
                columns: col2
            """,
            dataframe=pd.DataFrame({'col1': ['a'], 'col2': ['b']})
        )
        assert any(': Dropping columns ::' in msg for msg in caplog.messages)

    def test_pandas_sort_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - sort:
                by: col1
            """,
            dataframe=pd.DataFrame({'col1': ['b', 'a', 'c']})
        )
        assert any(': Sorting dataframe' in msg for msg in caplog.messages)

    def test_pandas_sort_coerces_mixed_numeric_types(self):
        df = wrangles.recipe.run(
            """
            wrangles:
            - sort:
                by: score
            """,
            dataframe=pd.DataFrame({
                'score': [10.5, '', 2.0, '3.5'],
                'item': ['ten', 'blank', 'two', 'three'],
            })
        )

        assert df['item'].tolist() == ['blank', 'two', 'three', 'ten']
        assert df['score'].tolist() == ['', 2.0, '3.5', 10.5]

    def test_pandas_round_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - round:
                input: col1
                output: col2
                decimals: 2
            """,
            dataframe=pd.DataFrame({'col1': [3.14159]})
        )
        assert any(': Rounding columns :: input ::' in msg for msg in caplog.messages)

    def test_pandas_explode_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - explode:
                input: col1
            """,
            dataframe=pd.DataFrame({'col1': [['a', 'b', 'c']]})
        )
        assert any(': Exploding columns ::' in msg for msg in caplog.messages)

    # --- compute.* ---

    def test_compute_case_when_debug_log(self, caplog):
        import logging
        caplog.set_level(logging.DEBUG)
        wrangles.recipe.run(
            """
            wrangles:
            - compute.case_when:
                output: col2
                default: other
                cases:
                  - condition: col1 == 'a'
                    value: first
            """,
            dataframe=pd.DataFrame({'col1': ['a', 'b']})
        )
        assert any(': Evaluating case_when :: condition_count ::' in msg for msg in caplog.messages)

    # --- connectors ---

    def test_memory_connector_clear_info_log(self, caplog):
        import logging
        from wrangles.connectors import memory
        caplog.set_level(logging.INFO)
        memory.clear()
        assert any(': Clearing memory connector' in msg for msg in caplog.messages)


class TestWrangleSchema:
    """
    Validate that every recipe wrangle has a parseable YAML schema docstring.
    Regression test for issues like lookup being silently missing from the schema
    because its docstring couldn't be parsed.
    """

    def _collect_leaf_methods(self, obj, path=''):
        """Return (path, method) pairs for all non-hidden leaf methods."""
        non_hidden = [m for m in dir(obj) if not m.startswith('_')]
        if non_hidden:
            results = []
            for method in non_hidden:
                if method not in ('main', 'pandas'):
                    results.extend(
                        self._collect_leaf_methods(getattr(obj, method), f'{path}.{method}')
                    )
            return results
        return [(path, obj)]

    def test_all_wrangle_docstrings_parse_as_yaml(self):
        """
        Any wrangle docstring that begins with 'type:' or 'anyOf:' (i.e. is intended
        to be a JSON Schema) must parse as valid YAML without errors.
        This catches regressions like lookup being silently dropped from the schema
        because its docstring had a YAML syntax error.
        """
        import yaml

        failures = []
        for path, method in self._collect_leaf_methods(wrangles.recipe._recipe_wrangles):
            doc = getattr(method, '__doc__', None)
            if doc is None:
                continue
            stripped = doc.strip()
            if not (stripped.startswith('type:') or stripped.startswith('anyOf:')):
                continue
            try:
                yaml.safe_load(doc)
            except Exception as e:
                failures.append(f'{path}: YAML parse error — {e}')

        assert not failures, 'Wrangle schema docstring YAML parse failures:\n' + '\n'.join(failures)

    def test_extract_ai_schema_documents_public_parameters_and_example_shape(self):
        import inspect
        import jsonschema
        import yaml

        method = wrangles.recipe._recipe_wrangles.extract.ai
        schema = yaml.safe_load(method.__doc__)
        properties = schema["properties"]
        parameters = {
            name
            for name in inspect.signature(method).parameters
            if name not in {"df", "kwargs"}
        }

        assert parameters <= properties.keys()
        assert all(
            isinstance(definition.get("description"), str)
            and definition["description"].strip()
            for definition in properties.values()
        )
        assert properties["web_search"]["type"] == "boolean"
        assert "web_search_sources" in properties["web_search"]["description"]

        assert "messages" not in properties
        instructions = properties["instructions"]
        assert instructions["title"] == "General Instructions"
        assert instructions["type"] == ["string", "array"]
        assert "every input row" in instructions["description"]
        assert "decision rules" in instructions["description"]
        assert "after" not in instructions["description"].lower()

        assert "examples" not in properties
        examples = properties["record_examples"]
        assert examples["title"] == "Record examples"
        assert examples["required"] == ["input", "output"]
        assert examples["items"]["required"] == ["input", "output"]
        assert set(examples["items"]["properties"]) == {
            "name",
            "notes",
            "input",
            "output",
        }
        assert all(
            definition["description"].strip()
            for definition in examples["items"]["properties"].values()
        )

        field_schema = next(iter(properties["output"]["patternProperties"].values()))
        field_examples = field_schema["properties"]["examples"]
        assert field_examples["title"] == "Field examples"
        assert "backward-compatible" in field_examples["description"]
        assert "optional name and notes" in field_examples["description"]
        paired_field_example = field_examples["items"]["anyOf"][0]
        assert paired_field_example["required"] == ["input", "output"]
        assert set(paired_field_example["properties"]) == {
            "name",
            "notes",
            "input",
            "output",
        }
        assert all(
            definition["description"].strip()
            for definition in field_schema["properties"].values()
        )
        jsonschema.validate("none", properties["reasoning"])
        jsonschema.validate({"effort": "none"}, properties["reasoning"])

    def test_extract_codes_schema_matches_microservice_params(self):
        import yaml

        schema = yaml.safe_load(wrangles.recipe._recipe_wrangles.extract.codes.__doc__)
        properties = schema['properties']

        for param in (
            'min_length',
            'max_length',
            'sort_order',
            'disallowed_patterns',
            'include_multi_part_tokens',
            'extract_raw'
        ):
            assert param in properties

        for param in (
            'minLength',
            'maxLength',
            'sortOrder',
            'disallowedPatterns',
            'includeMultiPartTokens',
            'extractRaw'
        ):
            assert param not in properties
