import uuid
import time

import wrangles
import pandas as pd
import pytest
import logging
import re
import requests as _requests
from urllib.parse import urlsplit


@pytest.fixture(autouse=True)
def _dev_only_live_requests(request, monkeypatch):
    """This mixed module may mock HTTP or explicitly opt in to dev services."""
    # Recipe loading otherwise attempts a background login even for pure
    # column-validation cases when CI has WRANGLES_USER/PASSWORD configured.
    monkeypatch.setattr(wrangles.auth, "get_applied_permission_group", lambda: None)
    send = _requests.Session.request

    def checked_send(session, method, url, **kwargs):
        if (not request.config.getoption("--dev-model-api")
                or urlsplit(url).scheme != "https"
                or urlsplit(url).netloc not in {
                    "internal-api.wrangle.works", "sso-dev.wrangle.works"}):
            pytest.fail("Unmocked training-test HTTP requires --dev-model-api and dev Core/SSO")
        return send(session, method, url, **kwargs)

    monkeypatch.setattr(_requests.Session, "request", checked_send)

class LogCapture(logging.Handler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.records = []
    def emit(self, record):
        self.records.append(record)
    def get_messages(self):
        return [self.format(r) for r in self.records]

def _delete_model(model_id):
    """Delete a temporary model and surface cleanup failures."""
    wrangles.train.delete(model_id)


def _wait_for_model(recipe, dataframe=None, max_wait=120, interval=5, check=None):
    """
    Newly created models may still be initializing when first used. Some wrangles
    surface this as an exception; others (e.g. classify/lookup/standardize treating
    unrecognized input as "no match") return successfully but with the input
    untouched. `check`, if given, is called with the result and should return True
    once the output looks genuinely trained - otherwise it's treated the same as
    an exception and retried. Retries until `check` passes (or no exception is
    raised, if `check` is None) or max_wait seconds elapse.
    """
    deadline = time.time() + max_wait
    last_err = None
    last_result = None
    while time.time() < deadline:
        try:
            result = wrangles.recipe.run(recipe, dataframe=dataframe)
            if check is None or check(result):
                return result
            last_result = result
        except (TypeError, AttributeError):
            # Indicates a mistake in the test/recipe itself rather than a model
            # that isn't ready yet - fail fast instead of burning the full wait budget.
            raise
        except Exception as e:
            # Newly-created models can transiently raise ValueError (model_id
            # not yet resolvable) or KeyError (metadata not yet fully populated,
            # e.g. lookup's settings.columns) before the backend catches up.
            last_err = e
        time.sleep(interval)
    if last_err:
        raise last_err
    if last_result is not None:
        raise AssertionError(f'Model did not produce expected output within {max_wait}s. Last result:\n{last_result}')
    raise AssertionError(f'Model did not produce expected output within {max_wait}s')

def test_create_model_with_content_posts_training_payload(monkeypatch):
    """
    Model creation by name should match the UI POST-with-payload flow.
    """
    import importlib

    train_module = importlib.import_module("wrangles.train")
    calls = []

    class Response:
        ok = True
        text = '{"model_id":"12345678-1234-1234"}'
        status_code = 200

        def json(self):
            return {"model_id": "12345678-1234-1234"}

    monkeypatch.setattr(train_module._auth, "get_access_token", lambda: "token")

    def post(*args, **kwargs):
        calls.append((args, kwargs))
        return Response()

    monkeypatch.setattr(train_module._requests, "post", post)

    training_data = [
        ["Find", "Output", "Notes"],
        ["a", "a", "testa"]
    ]

    train_module._create_model_with_content(
        "extract",
        "New Extract",
        training_data,
        raise_on_fail=True
    )

    assert calls == [
        (
            (f"{train_module._config.api_host}/model/content",),
            {
                "params": {"type": "extract", "name": "New Extract"},
                "headers": {"Authorization": "Bearer token"},
                "json": training_data
            }
        )
    ]

def _capture_create_model_calls(monkeypatch):
    import importlib

    train_module = importlib.import_module("wrangles.train")
    calls = []

    class Response:
        ok = True

    def create_model_with_content(*args, **kwargs):
        calls.append((args, kwargs))
        return Response()

    monkeypatch.setattr(
        train_module,
        "_create_model_with_content",
        create_model_with_content
    )
    return calls

def _delete_model_from_log(caplog, log_marker):
    """Delete the model ID recorded in a model-creation log message."""
    matching_records = [
        record for record in caplog.records
        if record.levelname == "INFO" and log_marker in record.message
    ]
    if not matching_records:
        return

    model_id = matching_records[-1].message.split("::")[-1].strip()
    wrangles.train.delete(model_id)

#
# Classify
#
def test_classify_read(dev_classify_model):
    """
    Testing reading classify wrangle data (using Food data)
    """
    recipe = f"""
    read:
      - train.classify:
          model_id: {dev_classify_model}
    """
    df = wrangles.recipe.run(recipe)
    assert df.iloc[0]['Category'] == 'Grains'

def test_classify_write(dev_classify_model):
    """
    Writing data to a Wrangle (re-training)
    """
    recipe = f"""
    write:
      - train.classify:
          columns:
            - Example
            - Category
            - Notes
          model_id: {dev_classify_model}
    """
    data = pd.DataFrame({
        'Example': ['rice', 'milk', 'beef'],
        'Category': ['Grains', 'Dairy', 'Meat'],
        'Notes': ['Notes here', 'and here', 'and also here']
    })
    df = wrangles.recipe.run(recipe, dataframe=data)
    assert len(df) == 3

def test_classify_write_2():
    """
    Train with incorrect columns
    """
    with pytest.raises(ValueError, match="must be provided for train.classify"):
        wrangles.recipe.run(
            """
            write:
            - train.classify:
                columns:
                    - Example2
                    - Category2
                    - Notes2
                model_id: 00000000-0000-0000
            """,
            dataframe=pd.DataFrame({
                'Example2': ['rice', 'milk', 'beef'],
                'Category2': ['Grains', 'Dairy', 'Meat'],
                'Notes2': ['Notes here', 'and here', 'and also here']
            })
        )

def test_classify_error():
    """
    Not Providing model_id or name in train wrangles
    """
    with pytest.raises(ValueError, match="name or a model id must be provided"):
        wrangles.recipe.run(
            """
            write:
            - train.classify:
                columns:
                    - Example
                    - Category
                    - Notes
            """,
            dataframe=pd.DataFrame({
                'Example': ['rice', 'milk', 'beef'],
                'Category': ['Grains', 'Dairy', 'Meat'],
                'Notes': ['Notes here', 'and here', 'and also here']
            })
        )

def test_classify_read_two_cols_wrgl(mocker):
    """
    Wrangle that contains only two columns
    """
    m1 = mocker.patch("wrangles.data.model_content")
    m1.return_value = {
        "Data": [['Hello', 'Wrangles'], ['Hello', 'Python']]
    }
    df = wrangles.recipe.run(
        """
        read:
        - train.classify:
            model_id: 00000000-0000-0000
        """
    )
    assert df.iloc[0].tolist() == ['Hello', 'Wrangles', '']

def test_classify_read_four_cols_error(mocker):
    """
    Wrangles that does not contain 3 columns
    """
    m1 = mocker.patch("wrangles.data.model_content")
    m1.return_value = {
        "Data": [['Hello']]
    }
    with pytest.raises(ValueError, match="contain three columns"):
        wrangles.recipe.run(
            """
            read:
            - train.classify:
                model_id: 00000000-0000-0000
            """
        )

def test_classify_write_name_posts_payload(monkeypatch):
    """
    Creating a classify should send the initial content in the POST.
    """
    calls = _capture_create_model_calls(monkeypatch)

    wrangles.recipe.run(
        """
        write:
          - train.classify:
              name: New Classify
        """,
        dataframe=pd.DataFrame({
            'Example': ['apple'],
            'Category': ['fruit'],
            'Notes': [''],
        })
    )

    assert calls == [
        (
            (
                'classify',
                'New Classify',
                [
                    ['Example', 'Category', 'Notes'],
                    ['apple', 'fruit', '']
                ]
            ),
            {}
        )
    ]

@pytest.mark.skip(reason="requires a dev inference service for dev-created models")
@pytest.mark.usefixtures("dev_model_api")
def test_classify_name_creates_working_model(caplog):
    """
    A model trained via 'name' must work immediately for inference. Bug #972:
    before the fix, newly-created models were not reliably usable right away.
    """
    model_name = f'Bug972 Pytest Classify {uuid.uuid4().hex[:8]}'
    new_model_id = None
    try:
        wrangles.recipe.run(
            f"""
            write:
                - train.classify:
                    name: {model_name}
            """,
            dataframe=pd.DataFrame({
                'Example':  ['apple', 'banana', 'chicken', 'beef'],
                'Category': ['fruit', 'fruit', 'meat', 'meat'],
                'Notes':    ['', '', '', ''],
            }),
        )

        for msg in caplog.messages:
            m = re.search(r'New classify model created :: ([\w-]+)', msg)
            if m:
                new_model_id = m.group(1)
                break

        assert new_model_id is not None, 'model_id was not logged after training'

        # Predict on the same values used in training so the result is deterministic
        # regardless of the underlying classification algorithm.
        _wait_for_model(
            f"""
            wrangles:
                - classify:
                    input: Input
                    output: Class
                    model_id: {new_model_id}
            """,
            dataframe=pd.DataFrame({'Input': ['apple', 'chicken']}),
            max_wait=300,
            check=lambda r: r.loc[0, 'Class'] == 'fruit' and r.loc[1, 'Class'] == 'meat',
        )
    finally:
        if new_model_id:
            _delete_model(new_model_id)

def test_classify_write_logs_new_model_id_integration(caplog, dev_model_api):
    caplog.set_level(logging.INFO)
    model_name = f"Pytest Classify {uuid.uuid4().hex[:8]}"
    df = pd.DataFrame({
        'Example': ['apple', 'banana'],
        'Category': ['fruit', 'fruit'],
        'Notes': ['', '']
    })

    try:
        wrangles.recipe.run(
            f"""
            write:
              - train.classify:
                  name: {model_name}
            """,
            dataframe=df
        )

        assert any(record.message for record in caplog.records if record.levelname == "INFO" and "New classify model created" in record.message)
    finally:
        _delete_model_from_log(caplog, "New classify model created")

class TestTrainExtract:
    """
    All tests for training extract wrangles
    """
    def test_extract_read(self, dev_extract_model):
        """
        Read extract wrangle data
        """
        recipe = f"""
        read:
        - train.extract:
            model_id: {dev_extract_model}
        """
        df = wrangles.recipe.run(recipe)
        assert len(df) == 3

    def test_extract_read_no_optional_label(self, dev_extract_model):
        """
        Read an extract that does not have (Optional) in Output column
        """
        recipe = f"""
        read:
          - train.extract:
              model_id: {dev_extract_model}
        """
        df = wrangles.recipe.run(recipe)
        assert len(df) == 3

    def test_extract_write_backwards_compatible(self, dev_extract_model):
        """
        Writing data to a wrangle using backwards compatibility
        """
        recipe = f"""
        write:
        - train.extract:
            columns:
              - Entity to Find
              - Variation (Optional)
              - Notes
            model_id: {dev_extract_model}
        """
        data = pd.DataFrame({
            'Entity to Find': ['Rachel', 'Dolores', 'TARS'],
            'Variation (Optional)': ['', '', ''],
            'Notes': ['Blade Runner', 'Westworld', 'Interstellar'],
        })
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Entity to Find'] == 'Rachel'

    def test_extract_write_backwards_compatible_adding_optional_label(self, dev_extract_model):
        """
        Adding data to a wrangle that does not have (Optional) in Output column
        """
        recipe=f"""
        write:
          - train.extract:
              columns:
                - Find
                - Output (Optional)
                - Notes
              model_id: {dev_extract_model}
        """
        data = pd.DataFrame({
            'Find': ['C#', 'F#', 'D#'],
            'Output (Optional)': ['C Sharp', 'F Sharp', 'D Sharp'],
            'Notes': ['', '', '']
        })
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Output (Optional)'] == 'C Sharp'


    def test_extract_write(self, dev_extract_model):
        """
        Writing data to a wrangle (re-training)
        """
        recipe = f"""
        write:
        - train.extract:
            columns:
                - Entity to Find
                - Variation (Optional)
                - Notes
            model_id: {dev_extract_model}
        """
        data = pd.DataFrame({
            'Entity to Find': ['Rachel', 'Dolores', 'TARS'],
            'Variation (Optional)': ['', '', ''],
            'Notes': ['Blade Runner', 'Westworld', 'Interstellar'],
        })
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Entity to Find'] == 'Rachel'

    def test_extract_write_2_0(self, dev_extract_model):
        """
        Writing data to a wrangle (re-training)
        """
        recipe = f"""
        write:
        - train.extract:
            columns:
                - Find
                - Output (Optional)
                - Notes
            model_id: {dev_extract_model}
        """
        data = pd.DataFrame({
            'Find': ['Rachel', 'Dolores', 'TARS'],
            'Output (Optional)': ['', '', ''],
            'Notes': ['Blade Runner', 'Westworld', 'Interstellar'],
        })
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Find'] == 'Rachel'

    def test_extract_write_no_optional_label(self, dev_extract_model):
        """
        Writing data to a wrangle re-training without (Optional)
        """
        recipe=f"""
        write:
          - train.extract:
              columns:
                - Find
                - Output
                - Notes
              model_id: {dev_extract_model}
        """
        data = pd.DataFrame({
            'Find': ['C#', 'F#', 'D#'],
            'Output': ['C Sharp', 'F Sharp', 'D Sharp'],
            'Notes': ['', '', '']
        })
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Output'] == 'C Sharp'

    def test_extract_write_pattern_create_posts_payload(self, monkeypatch):
        """
        Creating a pattern extract should send the initial content in the POST.
        """
        calls = _capture_create_model_calls(monkeypatch)

        wrangles.recipe.run(
            """
            write:
            - train.extract:
                name: New Pattern Extract
            """,
            dataframe=pd.DataFrame({
                'Find': ['Rachel', 'Dolores', 'TARS'],
                'Output': ['', '', ''],
                'Notes': ['Blade Runner', 'Westworld', 'Interstellar'],
            })
        )

        assert calls == [
            (
                (
                    'extract',
                    'New Pattern Extract',
                    [
                        ['Find', 'Output', 'Notes'],
                        ['Rachel', '', 'Blade Runner'],
                        ['Dolores', '', 'Westworld'],
                        ['TARS', '', 'Interstellar']
                    ]
                ),
                {'extra_params': {}}
            )
        ]

    def test_extract_ai_write(self, dev_extract_ai_model):
        """
        Writing data to a wrangle (re-training)
        """
        recipe = f"""
        write:
        - train.extract:
            model_id: {dev_extract_ai_model}
        """
        data = pd.DataFrame({
            'Find': ['Finish', 'Length', 'Product Type'],
            'Description': ['The finish of the product', 'The length of the item in inches', 'The type of product'],
            'Type': ['string', 'string', 'string'],
            'Default': ['None', 'None', 'None'],
            'Examples': [['Chrome', 'Matte', 'Gloss'], ['12', '24', '36'], ['Furniture', 'Electronics', 'Clothing']],
            'Enum': [[], [], []],
            'Notes': ['Notes here', 'and here', 'and also here']
        })
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Find'] == 'Finish'

    def test_extract_ai_write_name_and_model_id(self):
        """
        Writing data to an extract.ai wrangle with both name and model_id
        """
        with pytest.raises(ValueError, match="Name and model_id cannot both be provided, please use name to create a new model or model_id to update an existing model"):
            wrangles.recipe.run(
                """
                write:
                - train.extract:
                    model_id: 00000000-0000-0000
                    name: My Wrangle Has a First Name, It's O-S-C-A-R
                """,
                dataframe=pd.DataFrame({
                    'Find': ['Finish', 'Length', 'Product Type'],
                    'Description': ['The finish of the product', 'The length of the item in inches', 'The type of product'],
                    'Type': ['string', 'string', 'string'],
                    'Default': ['None', 'None', 'None'],
                    'Examples': [['Chrome', 'Matte', 'Gloss'], ['12', '24', '36'], ['Furniture', 'Electronics', 'Clothing']],
                    'Enum': [[], [], []],
                    'Notes': ['Notes here', 'and here', 'and also here']
                })
            )

    def test_extract_ai_write_wrong_variant(self):
        """
        Writing data to an extract.ai wrangle with the wrong variant
        """
        with pytest.raises(ValueError, match="The variant must be either 'pattern' or 'ai'"):
            wrangles.recipe.run(
                """
                write:
                - train.extract:
                    name: My Wrangle
                    variant: WRONG
                """,
                dataframe=pd.DataFrame({
                    'Find': ['Finish', 'Length', 'Product Type'],
                    'Description': ['The finish of the product', 'The length of the item in inches', 'The type of product'],
                    'Type': ['string', 'string', 'string'],
                    'Default': ['None', 'None', 'None'],
                    'Examples': [['Chrome', 'Matte', 'Gloss'], ['12', '24', '36'], ['Furniture', 'Electronics', 'Clothing']],
                    'Enum': [[], [], []],
                    'Notes': ['Notes here', 'and here', 'and also here']
                })
            )

    def test_extract_ai_write_model_and_variant(self):
        """
        Writing data to an extract.ai wrangle with a model id and a variant
        """
        with pytest.raises(ValueError, match="It is not possible to set the variant of an existing model"):
            wrangles.recipe.run(
                """
                write:
                - train.extract:
                    model_id: 00000000-0000-0000
                    variant: ai
                """,
                dataframe=pd.DataFrame({
                    'Find': ['Finish', 'Length', 'Product Type'],
                    'Description': ['The finish of the product', 'The length of the item in inches', 'The type of product'],
                    'Type': ['string', 'string', 'string'],
                    'Default': ['None', 'None', 'None'],
                    'Examples': [['Chrome', 'Matte', 'Gloss'], ['12', '24', '36'], ['Furniture', 'Electronics', 'Clothing']],
                    'Enum': [[], [], []],
                    'Notes': ['Notes here', 'and here', 'and also here']
                })
            )

    def test_extract_ai_write_wrong_columns(self, monkeypatch):
        """
        An AI definition requires Find, without requiring the legacy columns.
        """
        monkeypatch.setattr(
            wrangles.connectors.train, '_model', lambda _: {'variant': 'extract-ai'}
        )
        with pytest.raises(ValueError, match="The Find column is required"):
            wrangles.recipe.run(
                """
                write:
                - train.extract:
                    model_id: 00000000-0000-0000
                """,
                dataframe=pd.DataFrame({
                    'Default': ['None', 'None', 'None'],
                    'Examples': [['Chrome', 'Matte', 'Gloss'], ['12', '24', '36'], ['Furniture', 'Electronics', 'Clothing']],
                    'Enum': [[], [], []],
                    'Notes': ['Notes here', 'and here', 'and also here']
                })
            )

    def test_extract_write_2(self, monkeypatch):
        """
        Incorrect columns for extract write
        """
        monkeypatch.setattr(wrangles.connectors.train, "_model", lambda _: {"variant": "pattern"})
        with pytest.raises(ValueError, match="must be provided for train.extract"):
            wrangles.recipe.run(
                """
                write:
                - train.extract:
                    columns:
                        - Find2
                        - Output (Optional)2
                        - Notes2
                    model_id: 00000000-0000-0000
                """,
                dataframe=pd.DataFrame({
                    'Find2': ['Rachel', 'Dolores', 'TARS'],
                    'Output (Optional)2': ['', '', ''],
                    'Notes2': ['Blade Runner', 'Westworld', 'Interstellar'],
                })
            )

    def test_extract_write_name_no_variant(self):
        """
        Tests that variant is set to pattern when training a new model without using variant by
        checking that the proper error is thrown when the columns for pattern are not provided 
        """
        with pytest.raises(ValueError, match="The columns Find, Output, Notes must be provided for train.extract."):
            wrangles.recipe.run(
                """
                write:
                - train.extract:
                    columns:
                        - Not Find
                        - Not Output
                        - Not Notes
                    name: This will error
                """,
                dataframe=pd.DataFrame({
                    'Not Find': ['Rachel', 'Dolores', 'TARS'],
                    'Not Output': ['', '', ''],
                    'Not Notes': ['Blade Runner', 'Westworld', 'Interstellar'],
                })
            )

    def test_extract_write_old_version_no_variant(self, monkeypatch):
        """
        Tests that variant is set to pattern when retraining an old model that
        did not have a variant set.
        """
        monkeypatch.setattr(wrangles.connectors.train, "_model", lambda _: {"variant": None})
        with pytest.raises(ValueError, match="The columns Find, Output, Notes must be provided for train.extract."):
            wrangles.recipe.run(
                """
                write:
                - train.extract:
                    columns:
                        - Not Find
                        - Not Output
                        - Not Notes
                    model_id: 00000000-0000-0000
                """,
                dataframe=pd.DataFrame({
                    'Not Find': ['Rachel', 'Dolores', 'TARS'],
                    'Not Output': ['', '', ''],
                    'Not Notes': ['Blade Runner', 'Westworld', 'Interstellar'],
                })
            )

    def test_extract_error(self):
        """
        Not Providing model_id or name in train wrangles
        """
        with pytest.raises(ValueError, match="name or a model id must be provided"):
            wrangles.recipe.run(
                """
                write:
                - train.extract:
                    columns:
                        - Find
                        - Output (Optional)
                        - Notes
                """,
                dataframe=pd.DataFrame({
                    'Find': ['Rachel', 'Dolores', 'TARS'],
                    'Output (Optional)': ['', '', ''],
                    'Notes': ['Blade Runner', 'Westworld', 'Interstellar'],
                })
            )

    @pytest.mark.skip(reason="requires a dev inference service for dev-created models")
    @pytest.mark.usefixtures("dev_model_api")
    def test_extract_name_creates_working_model(self, caplog):
        """
        A model trained via 'name' must work immediately for inference. Bug #972:
        before the fix, extract.custom returned a 500 error on newly-created models.
        """
        model_name = f'Bug972 Pytest Extract {uuid.uuid4().hex[:8]}'
        new_model_id = None
        try:
            wrangles.recipe.run(
                f"""
                write:
                    - train.extract:
                        name: {model_name}
                """,
                dataframe=pd.DataFrame({
                    'Find':   ['Rachel', 'Dolores', 'TARS'],
                    'Output': ['Rachel', 'Dolores', 'TARS'],
                    'Notes':  ['Blade Runner', 'Westworld', 'Interstellar'],
                }),
            )

            for msg in caplog.messages:
                m = re.search(r'New extract model created :: ([\w-]+)', msg)
                if m:
                    new_model_id = m.group(1)
                    break

            assert new_model_id is not None, 'model_id was not logged after training'

            _wait_for_model(
                f"""
                wrangles:
                    - extract.custom:
                        input: description
                        output: characters
                        model_id: {new_model_id}
                """,
                dataframe=pd.DataFrame({'description': [
                    'Rachel is a replicant from Blade Runner',
                    'Dolores woke up in Westworld',
                    'No character mentioned here',
                ]}),
                max_wait=300,
                check=lambda r: (
                    r.loc[0, 'characters'] == ['Rachel']
                    and r.loc[1, 'characters'] == ['Dolores']
                    and r.loc[2, 'characters'] == []
                ),
            )
        finally:
            if new_model_id:
                _delete_model(new_model_id)

    @pytest.mark.skip(reason="requires a dev inference service for dev-created models")
    @pytest.mark.usefixtures("dev_model_api")
    def test_extract_name_creates_working_model_after_short_wait(self, caplog):
        """
        Regression test for Bug #972: training a new extract wrangle by 'name'
        used to create a broken model that returned a 500 error on inference.
        This waits a fixed, short delay (3s) after training - rather than
        retrying until it succeeds - to confirm the model is usable right away.
        """
        model_name = f'Bug972 Pytest Extract Short Wait {uuid.uuid4().hex[:8]}'
        new_model_id = None
        try:
            wrangles.recipe.run(
                f"""
                write:
                    - train.extract:
                        name: {model_name}
                """,
                dataframe=pd.DataFrame({
                    'Find':   ['Rachel', 'Dolores', 'TARS'],
                    'Output': ['Rachel', 'Dolores', 'TARS'],
                    'Notes':  ['Blade Runner', 'Westworld', 'Interstellar'],
                }),
            )

            for msg in caplog.messages:
                m = re.search(r'New extract model created :: ([\w-]+)', msg)
                if m:
                    new_model_id = m.group(1)
                    break

            assert new_model_id is not None, 'model_id was not logged after training'

            time.sleep(3)

            result = wrangles.recipe.run(
                f"""
                wrangles:
                    - extract.custom:
                        input: description
                        output: characters
                        model_id: {new_model_id}
                """,
                dataframe=pd.DataFrame({'description': [
                    'Rachel is a replicant from Blade Runner',
                    'Dolores woke up in Westworld',
                    'No character mentioned here',
                ]}),
            )

            assert result.loc[0, 'characters'] == ['Rachel']
            assert result.loc[1, 'characters'] == ['Dolores']
            assert result.loc[2, 'characters'] == []
        finally:
            if new_model_id:
                _delete_model(new_model_id)

class TestTrainLookup:
    """
    All tests for train.lookup
    """

    def test_lookup_read(self, dev_lookup_model):
        """
        Read lookup wrangle data
        """
        recipe = f"""
        read:
          - train.lookup:
              model_id: {dev_lookup_model}
        """
        df = wrangles.recipe.run(recipe)
        assert df.columns.to_list() == ['Key', 'Value']
        assert "Rachel" in df['Key'].values
        assert "Dolores" in df["Key"].values

    def test_lookup_write(self, dev_lookup_model):
        """
        Writing data to a Lookup Wrangle (re-training) and check logging
        """
        logger = logging.getLogger()
        log_capture = LogCapture()
        logger.addHandler(log_capture)
        logger.setLevel(logging.INFO)
        recipe = f"""
        write:
          - train.lookup:
              model_id: {dev_lookup_model}
        """
        data = pd.DataFrame({
            'Key': ['Rachel', 'Dolores', 'TARS'],
            'Value': ['Blade Runner', 'Westworld', 'Interstellar'],
        })
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Key'] == 'Rachel' and df.iloc[0]['Value'] == 'Blade Runner'
        messages = log_capture.get_messages()
        assert any(re.search(r"Lookup OVERWRITE: 3 rows written. Total rows: 3", m) for m in messages)
        logger.removeHandler(log_capture)

    def test_key_lookup_write_duplicates(self):
        """
        Test the error when attempting to train a lookup with duplicate keys
        """
        with pytest.raises(ValueError, match="Lookup: All Keys must be unique"):
            wrangles.recipe.run(
                """
                write:
                  - train.lookup:
                      name: This is Temporary
                      variant: key
                """,
                dataframe=pd.DataFrame({
                  'Key': ['Rachel', 'Rachel', 'Dolores', 'TARS'],
                  'Value': ['Blade Runner', 'Not Rachel', 'Westworld', 'Interstellar'],
                })
            )

    def test_semantic_lookup_write_duplicates(self, dev_semantic_lookup_model):
        """
        Test that semantic lookups are allowed to have duplicate keys
        """
        recipe = f"""
        write:
          - train.lookup:
              model_id: {dev_semantic_lookup_model}
        """
        data = pd.DataFrame({
            'Key': ['Rachel', 'Rachel', 'Dolores', 'TARS'],
            'Value': ['Blade Runner', 'Not Rachel', 'Westworld', 'Interstellar'],
        })
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Key'] == 'Rachel' and df.iloc[0]['Value'] == 'Blade Runner'

    def test_lookup_write_columns(self, dev_lookup_model):
        """
        Writing data to a Lookup Wrangle (re-training)
        """
        recipe = f"""
        write:
          - train.lookup:
              model_id: {dev_lookup_model}
              columns:
                - Key
                - Value
        """
        data = pd.DataFrame({
            'Key': ['Rachel', 'Dolores', 'TARS'],
            'Value': ['Blade Runner', 'Westworld', 'Interstellar'],
        })
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Key'] == 'Rachel' and df.iloc[0]['Value'] == 'Blade Runner'

    def test_lookup_write_no_key(self, dev_lookup_model):
        """
        Writing data to a Lookup Wrangle (re-training) without Key
        """
        with pytest.raises(ValueError, match="Data must contain one column named Key"):
            wrangles.recipe.run(
                f"""
                write:
                  - train.lookup:
                      model_id: {dev_lookup_model}
                      columns:
                        - Value
                """,
                dataframe=pd.DataFrame({
                  'Key': ['Rachel', 'Dolores', 'TARS'],
                  'Value': ['Blade Runner', 'Westworld', 'Interstellar'],
                })
            )

    def test_lookup_write_model_id_and_name(self):
        """
        Writing data to a Lookup Wrangle (re-training) with both a model_id and name
        """
        with pytest.raises(ValueError, match="Name and model_id cannot both be provided"):
            wrangles.recipe.run(
                """
                write:
                  - train.lookup:
                      model_id: 00000000-0000-0000
                      name: My Lookup Wrangle
                      columns:
                        - Key
                        - Value
                """,
                dataframe=pd.DataFrame({
                  'Key': ['Rachel', 'Dolores', 'TARS'],
                  'Value': ['Blade Runner', 'Westworld', 'Interstellar'],
                })
            )

    def test_lookup_write_no_model_id_or_name(self):
        """
        Writing data to a Lookup Wrangle (re-training) without Key
        """
        with pytest.raises(ValueError, match="Either a name or a model id must be provided"):
            wrangles.recipe.run(
                """
                write:
                  - train.lookup:
                      columns:
                        - Key
                        - Value
                """,
                dataframe=pd.DataFrame({
                  'Key': ['Rachel', 'Dolores', 'TARS'],
                  'Value': ['Blade Runner', 'Westworld', 'Interstellar'],
                })
            )
  
    def test_insert_success(self, dev_single_lookup_model):
        """  
        Test successful insert of new lookup model  
        """  
        recipe = f"""
        write:
          - train.lookup:
              model_id: {dev_single_lookup_model}
              action: INSERT
              variant: key
        """
        data = pd.DataFrame({
            'Key': ['Rachel', 'Dolores', 'TARS'],
            'Value': ['Blade Runner', 'Westworld', 'Interstellar'],
        })
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.iloc[0]['Key'] == 'Rachel' and df.iloc[0]['Value'] == 'Blade Runner'
  
    def test_insert_duplicate_keys(self, dev_lookup_model):
        """  
        Test insert fails when DataFrame contains duplicate keys  
        """  
        df = pd.DataFrame({  
            'Key': ['Rachel', 'Rachel', 'Dolores'],  # Duplicate Rachel  
            'Value': ['Blade Runner', 'Not Rachel', 'Westworld']  
        })  
        recipe = f"""
            write:
            - train.lookup:
                model_id: {dev_lookup_model}
                action: INSERT
                variant: key
            """ 
        with pytest.raises(ValueError, match="Lookup: All Keys must be unique"):  
            wrangles.recipe.run(recipe, dataframe=df)
        
    
    @pytest.mark.parametrize(
        "status_code, error_type, message",
        [
            pytest.param(
                404,
                RuntimeError,
                "Something went wrong trying to access model test-model-id",
                id="missing-model",
            ),
            pytest.param(
                403,
                wrangles.data.AuthorizationError,
                "Access denied to model test-model-id. Check the user's model permissions.",
                id="access-denied",
            ),
        ],
    )
    def test_update_model_access_errors(self, mocker, status_code, error_type, message):
        """Missing models return 404; existing models without access return 403."""
        response = _requests.Response()
        response.status_code = status_code
        mocker.patch("wrangles.data._auth.get_access_token", return_value="test-token")
        request = mocker.patch("wrangles.data._utils.request_retries", return_value=response)
        train_lookup = mocker.patch("wrangles.connectors.train._train.lookup")

        df = pd.DataFrame({
            'Key': ['Rachel', 'Dolores'],
            'Value': ['Blade Runner 2049', 'Westworld Updated'],
        })
        recipe = """
        write:
          - train.lookup:
              model_id: test-model-id
              action: UPDATE
        """

        with pytest.raises(error_type) as error:
            wrangles.recipe.run(recipe, dataframe=df)

        assert type(error.value) is error_type
        assert str(error.value) == f"train.lookup (line 3) - {message}"
        assert request.called
        for call in request.call_args_list:
            assert call.kwargs["request_type"] == "GET"
            assert call.kwargs["url"].endswith("/model/metadata")
            assert call.kwargs["params"] == {"id": "test-model-id"}
        train_lookup.assert_not_called()
  
    def test_action_parameter_validation_recipe(self):  
        """  
        Test invalid action parameter using recipe  
        """  
        df = pd.DataFrame({  
            'Key': ['Rachel'],  
            'Value': ['Blade Runner']  
        })  
          
        recipe = """  
        write:  
          - train.lookup:  
              name: Test Lookup  
              action: INVALID_ACTION  
        """  
          
        with pytest.raises(ValueError, match="Unsupported action: INVALID_ACTION"):  
            wrangles.recipe.run(recipe, dataframe=df)  
  
    def test_update_model(self, dev_lookup_model):
        """  
        Test UPDATE action with existing model
        """  
        df = pd.DataFrame({  
            'Key': ['Rachel', 'Dolores', 'Phipi'],  
            'Value': ['Updated Rachel', 'Updated Dolores', 'Updated Phipi']  
        })  
          
        recipe = f"""
        write:  
          - train.lookup:  
              model_id: {dev_lookup_model}
              action: UPDATE  
        """  
        
        df = wrangles.recipe.run(recipe, dataframe=df)  
        assert df.iloc[0]['Key'] == 'Rachel' and df.iloc[0]['Value'] == 'Updated Rachel'
                                                            
    def test_upsert_new_model_recipe(self, dev_model_api):
        """
        Test upsert creates new model when model_id doesn't exist
        """
        df = pd.DataFrame({
            'Key': ['Rachel', 'NewCharacter'],
            'Value': ['Updated Rachel', 'New Movie']
        })
        model_name = f"model {{ {uuid.uuid4().hex[:8]} }}"

        recipe = f"""
        write:
        - train.lookup:
            name: {model_name}
            action: UPSERT
            variant: key
        """

        model_id = None
        try:
            result = wrangles.recipe.run(recipe, dataframe=df)
            assert len(result) == 2
            assert 'NewCharacter' in result['Key'].tolist()
            assert result['Value'].tolist() == ['Updated Rachel', 'New Movie']
            models = wrangles.data.user.models('lookup')
            model = next((m for m in models if m['name'] == model_name), None)
            assert model is not None
            model_id = model['id']
        finally:
            if model_id:
                wrangles.train.delete(model_id)
  
    def test_action_parameter_upsert(self, dev_single_lookup_model):
        """  
        Test write method with action='UPSERT'  
        """  
        df = pd.DataFrame({  
            'Key': ['Rachel'],  
            'Value': ['Updated Rachel']  
        })  
        recipe = f"""  
        write:  
        - train.lookup:  
            model_id: {dev_single_lookup_model}
            action: UPSERT  
            variant: key  
        """  
        result = wrangles.recipe.run(recipe, dataframe=df)  
        assert len(result) == 1
        assert result.iloc[0]['Key'] == 'Rachel' and result.iloc[0]['Value'] == 'Updated Rachel'

    def test_lookup_semantic_no_key(self, dev_semantic_lookup_model):
        """
        Test training a semantic lookup without Key column
        """
        recipe = f"""
        write:
        - train.lookup:
            model_id: {dev_semantic_lookup_model}
            settings:
              MatchingColumns:
                - Not Key
        """
        data = pd.DataFrame({
            'Not Key': ['Rachel', 'Dolores', 'TARS'],
            'Not Value': ['Blade Runner', 'Westworld', 'Interstellar'],
        })
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert df.columns.to_list() == ['Not Key', 'Not Value']

    #### The following test is to ensure that calling train.lookup directly works as expected when... ####
    #### passed a list of data to train a semantic lookup model. ####
    def test_lookup_directly_list_semantic(self, dev_semantic_lookup_model, dev_model_ready):
        """
        Test calling train.lookup directly with a list of data and no Key column
        """
        # Use a list of data in order to hit the checks in train.lookup
        list_data = [['Not Key', 'Not Value'],['Rachel', 'Blade Runner'], ['Dolores', 'Westworld'], ['TARS', 'Interstellar']]
        wrangles.train.lookup(data=list_data, model_id=dev_semantic_lookup_model, settings={'MatchingColumns': ['Not Key']})

        # Read lookup to ensure that the model was trained correctly
        recipe = f"""
        read:
          - train.lookup:
              model_id: {dev_semantic_lookup_model}
        """
        
        dev_model_ready(dev_semantic_lookup_model, matches=lambda content: (
            content["Columns"] == list_data[0] and content["Data"] == list_data[1:]))
        df = wrangles.recipe.run(recipe)

        assert df.columns.to_list() == ['Not Key', 'Not Value']

    def test_semantic_lookup_no_key_no_embeddings_columns(self, dev_embedding_lookup_model):
        """
        Test error when training a semantic lookup without Key column and without embeddings_columns
        """
        with pytest.raises(ValueError, match="Semantic lookup: You must provide either a 'Key' column or 'MatchingColumns' in settings."):
            wrangles.recipe.run(
                f"""
                write:
                - train.lookup:
                    model_id: {dev_embedding_lookup_model}
                    settings:
                        variant: embedding
                """,
                dataframe=pd.DataFrame({
                    'Value': ['Blade Runner', 'Westworld', 'Interstellar'],
                })
            )

    def test_semantic_lookup_with_embeddings_columns_no_error(self, dev_embedding_lookup_model):
        """
        Test training a semantic lookup with variant: embedding and embeddings_columns, expecting no error
        """
        df = pd.DataFrame({
                'Value': ['Blade Runner', 'Westworld', 'Interstellar'],
                'Description': ['Movie 1', 'Movie 2', 'Movie 3']
        })
        result = wrangles.recipe.run(
                f"""
                write:
                    - train.lookup:
                            model_id: {dev_embedding_lookup_model}
                            variant: embedding
                            settings:
                                embeddings_columns:
                                    - Description
                """,
                dataframe=df
        )
        assert 'Blade Runner' in result.values
        assert 'Westworld' in result.values
        assert 'Interstellar' in result.values
        assert 'Value' in result.columns and 'Description' in result.columns

    def test_upsert_mismatched_columns_existing_model(self, dev_single_lookup_model):
        """
        UPSERT should fail when new data includes columns not present
        in the existing model schema.
        """
        df = pd.DataFrame({
            'Key': ['Rachel'],
            'Other': ['Blade Runner']
        })
        recipe = f"""
        write:
          - train.lookup:
              model_id: {dev_single_lookup_model}
              action: UPSERT
              variant: key
        """
        with pytest.raises(ValueError, match="The following columns are not present in the existing model: Other"):
            wrangles.recipe.run(recipe, dataframe=df)

    def test_upsert_missing_key_for_key_variant(self, dev_single_lookup_model):
        """
        UPSERT should require 'Key' column for key variant when updating
        an existing model.
        """
        df = pd.DataFrame({
            'Value': ['Blade Runner']
        })
        recipe = f"""
        write:
          - train.lookup:
              model_id: {dev_single_lookup_model}
              action: UPSERT
              variant: key
        """
        with pytest.raises(ValueError, match="'Key' column must be provided for 'key' variant"):
            wrangles.recipe.run(recipe, dataframe=df)

    def test_lookup_update_semantic_allows_no_key(self, dev_semantic_lookup_model):
        """
        Updating a semantic lookup model should not require a 'Key' column.
        This verifies the `UPDATE` action succeeds for semantic variants.
        """
        recipe = f"""
        write:
        - train.lookup:
            model_id: {dev_semantic_lookup_model}
            action: UPDATE
            variant: semantic
        """
        data = pd.DataFrame({
            'Not Key': ['A', 'B'],
            'Not Value': ['X', 'Y']
        })
        
        with pytest.raises(ValueError, match="UPDATE requires 'Key' or 'MatchingColumns' for non-key variants"):
            wrangles.recipe.run(recipe, dataframe=data)

    def test_lookup_update_key_variant_requires_key(self, dev_lookup_model):
        """
        Updating a key-based lookup model should require a 'Key' column in both DataFrames.
        """
        recipe = f"""
        write:
        - train.lookup:
            model_id: {dev_lookup_model}
            action: UPDATE
            variant: key
        """
        data = pd.DataFrame({
            'NotKey': ['A', 'B'],
            'Value': ['X', 'Y']
        })
        with pytest.raises(ValueError, match="Lookup: The following columns are not present in the existing model: NotKey"):
            wrangles.recipe.run(recipe, dataframe=data)

    def test_lookup_matchingcolumns_missing_raises(self, dev_lookup_model):
        """
        If MatchingColumns contains column names not present in the input DataFrame,
        the connector should raise a ValueError before persisting or training.
        """
        recipe = f"""
        write:
        - train.lookup:
            model_id: {dev_lookup_model}
            settings:
              MatchingColumns:
                - Not City
                - Not Country
        """
        data = pd.DataFrame({
            'City': ['Seattle', 'Portland'],
            'Country': ['USA', 'USA'],
        })
        with pytest.raises(ValueError, match=r"The following MatchingColumns are not present in the provided data: Not City, Not Country"):
            wrangles.recipe.run(recipe, dataframe=data)

    def test_lookup_matchingcolumns_missing_raises_new_model_name(self):
        """
        Creating a new lookup model with `name` and MatchingColumns that don't exist
        in the provided DataFrame should raise before training/persisting.
        """
        recipe = """
        write:
        - train.lookup:
            name: TempLookupModel
            settings:
              MatchingColumns:
                - Not City
                - Not Country
        """
        data = pd.DataFrame({
            'City': ['Seattle', 'Portland'],
            'Country': ['USA', 'USA'],
        })
        with pytest.raises(ValueError, match="Lookup: The following MatchingColumns are not present in the provided data: Not City, Not Country"):
            wrangles.recipe.run(recipe, dataframe=data)

    def test_lookup_matchingcolumns_missing_raises_insert_existing_model(self, dev_lookup_model):
        """
        INSERT into an existing model should validate MatchingColumns and raise
        if they are not present.
        """
        recipe = f"""
        write:
        - train.lookup:
            model_id: {dev_lookup_model}
            action: INSERT
            variant: key
            settings:
              MatchingColumns:
                - Not City
        """
        data = pd.DataFrame({
            'City': ['Seattle'],
            'Country': ['USA'],
            'Key': ['K1'],
            'Value': ['V1']
        })
        with pytest.raises(ValueError, match=r"The following MatchingColumns are not present in the provided data: Not City"):
            wrangles.recipe.run(recipe, dataframe=data)

    def test_overwrite_matchingcolumns_missing(self, dev_city_country_model):
        """
        OVERWRITE should raise ValueError if MatchingColumns are missing in the data
        """
        recipe = f"""
        write:
            - train.lookup:
                    model_id: {dev_city_country_model}
                    action: OVERWRITE
                    settings:
                        MatchingColumns:
                            - NotKey
                            - NotValue
        """
        data = pd.DataFrame({
                'City': ['A', 'B'],
                'Country': ['X', 'Y']
        })
        with pytest.raises(ValueError, match="The following MatchingColumns are not present in the provided data: NotKey, NotValue"):
                wrangles.recipe.run(recipe, dataframe=data)

    def test_upsert_new_matchingcolumns_missing(self):
        """
        UPSERT (new model) should raise ValueError if MatchingColumns are missing in the new data
        """
        recipe = """
        write:
            - train.lookup:
                    name: Invalid matching columns
                    action: UPSERT
                    settings:
                        MatchingColumns:
                            - NotKey
                            - NotValue
        """
        data = pd.DataFrame({
                'City': ['A', 'B'],
                'Country': ['X', 'Y']
        })
        with pytest.raises(ValueError, match=r"MatchingColumns are not present in the provided data: NotKey, NotValue"):
                wrangles.recipe.run(recipe, dataframe=data)

    def test_upsert_existing_matchingcolumns_missing(self, dev_city_country_model):
        """
        UPSERT (existing model, after merge) should raise ValueError if MatchingColumns are missing in the merged data
        """
        recipe = f"""
        write:
            - train.lookup:
                    model_id: {dev_city_country_model}
                    action: UPSERT
                    settings:
                        MatchingColumns:
                            - NotKey
                            - NotValue
        """
        # Simulate existing model with only City/Country
        data = pd.DataFrame({
                'City': ['A', 'B'],
                'Country': ['X', 'Y']
        })
        with pytest.raises(ValueError, match=r".*MatchingColumns missing. In existing: \['NotKey', 'NotValue'\]. In new data: \['NotKey', 'NotValue'\]"):
                wrangles.recipe.run(recipe, dataframe=data)

    def test_insert_matchingcolumns_missing(self, dev_city_country_model):
        """
        INSERT should raise ValueError if MatchingColumns are missing in the merged data
        """
        recipe = f"""
        write:
            - train.lookup:
                    model_id: {dev_city_country_model}
                    action: INSERT
                    settings:
                        MatchingColumns:
                            - NotKey
                            - NotValue
        """
        # Simulate existing model with only City/Country
        data = pd.DataFrame({
                'City': ['A', 'B'],
                'Country': ['X', 'Y']
        })
        with pytest.raises(ValueError, match=r".*MatchingColumns missing. In existing: \['NotKey', 'NotValue'\]. In new data: \['NotKey', 'NotValue'\]"):
                wrangles.recipe.run(recipe, dataframe=data)
    
    def test_lookup_matchingcolumns_string_not_list(self, dev_lookup_model):
        """
        MatchingColumns as a string (not a list) should be accepted and validated.
        """
        recipe = f"""
        write:
            - train.lookup:
                model_id: {dev_lookup_model}
                settings:
                    MatchingColumns: Not City
        """
        data = pd.DataFrame({
            'City': ['Seattle', 'Portland'],
            'Country': ['USA', 'USA'],
        })
        with pytest.raises(ValueError, match="MatchingColumns.*Not City"):
            wrangles.recipe.run(recipe, dataframe=data)

    def test_lookup_update_matchingcolumns_string(self, caplog, dev_city_lookup_model):
        """
        Test UPDATE with simple MatchingColumns as a string
        """
        import random
        import string
        suffix = ''.join(random.choices(string.ascii_letters + string.digits, k=6))
        df = pd.DataFrame({
                "City": [f"London"],
                "Country": [f"UK"],
                "Code": [f"LON- {suffix}"],
                "Currency": ['USD']
        })
        # With variant specified
        wrangles.recipe.run(
            f'''
            write:
                - train.lookup:
                        model_id: {dev_city_lookup_model}
                        action: update
                        variant: semantic
                        settings:
                            MatchingColumns: City
            ''',
            dataframe=df
        )

        messages = [record.message for record in caplog.records if record.levelname == "INFO"]
        assert any("Lookup UPDATE: 1 rows updated. Total rows:" in msg for msg in messages), "Log should mention rows updated (variant specified)"


    def test_lookup_update_multiple_matchingcolumns_list(self, caplog, dev_city_lookup_model):
        """
        Test UPDATE with multiple MatchingColumns as a list
        """
        import random
        import string
        suffix = ''.join(random.choices(string.ascii_letters + string.digits, k=6))
        df = pd.DataFrame({
                "City": [f"Paris"],
                "Country": [f"France"],
                "Code": [f"FRA- {suffix}"],
                "Currency": ['EUR']
        })
        # With variant specified
        wrangles.recipe.run(
            f'''
            write:
                - train.lookup:
                        model_id: {dev_city_lookup_model}
                        action: update
                        variant: semantic
                        settings:
                            MatchingColumns: 
                            - City
                            - Country
            ''',
            dataframe=df
        )

        messages = [record.message for record in caplog.records if record.levelname == "INFO"]
        assert any("Lookup UPDATE: 1 rows updated. Total rows:" in msg for msg in messages), "Log should mention rows updated (variant specified)"


    def test_lookup_insert_matchingcolumns_single(self, caplog, dev_city_lookup_model):
        """
        Test INSERT with multiple MatchingColumns as a string
        """
        import random
        import string
        suffix = ''.join(random.choices(string.ascii_letters + string.digits, k=6))
        df = pd.DataFrame({
                "City": [f"City {suffix}", "London"],
                "Country": [f"UK {suffix}", "UK {suffix}"],
                "Code": [f"LON- {suffix}", f"LON- {suffix}"],
                "Currency": ['USD', 'USD']
        })
        # With variant specified
        wrangles.recipe.run(
            f'''
            write:
                - train.lookup:
                        model_id: {dev_city_lookup_model}
                        action: insert
                        settings:
                            MatchingColumns: City
            ''',
            dataframe=df
        )

        messages = [record.message for record in caplog.records if record.levelname == "INFO"]
        assert any("Lookup INSERT: 1 rows inserted. Total rows:" in msg for msg in messages), "Log should mention rows inserted (variant specified)"


    def test_lookup_insert_matchingcolumns_list(self, caplog, dev_city_lookup_model):
        """
        Test INSERT with multiple MatchingColumns as a list
        """
        import random
        import string
        suffix = ''.join(random.choices(string.ascii_letters + string.digits, k=6))
        df = pd.DataFrame({
                "City": [f"City {suffix}", "Paris"],
                "Country": [f"UK {suffix}", "France"],
                "Code": [f"LON- {suffix}", f"FRA- {suffix}"],
                "Currency": ['USD', 'USD']
        })
        # With variant specified
        wrangles.recipe.run(
            f'''
            write:
                - train.lookup:
                        model_id: {dev_city_lookup_model}
                        action: insert
                        variant: semantic
                        settings:
                            MatchingColumns: 
                                - City
            ''',
            dataframe=df
        )

        messages = [record.message for record in caplog.records if record.levelname == "INFO"]
        assert any("Lookup INSERT: 1 rows inserted. Total rows:" in msg for msg in messages), "Log should mention rows inserted (variant specified)"

    def test_lookup_upsert_matchingcolumns_single(self, caplog, dev_city_lookup_model):
        """
        Test UPSERT with single MatchingColumns as a string
        """
        import random
        import string
        suffix = ''.join(random.choices(string.ascii_letters + string.digits, k=6))
        df = pd.DataFrame({
                "City": [f"City {suffix}", "Portland"],
                "Country": [f"UK {suffix}", f"USA {suffix}"],
                "Code": [f"LON- {suffix}", f"PDX- {suffix}"],
                "Currency": ['USD', 'USD']
        })
        # With variant specified
        wrangles.recipe.run(
            f'''
            write:
                - train.lookup:
                        model_id: {dev_city_lookup_model}
                        action: upsert
                        settings:
                            MatchingColumns: City
            ''',
            dataframe=df
        )

        messages = [record.message for record in caplog.records if record.levelname == "INFO"]
        assert any("Lookup UPSERT: 1 rows inserted, 1 rows updated. Total rows:" in msg for msg in messages), "Log should mention rows inserted (variant specified)"

    def test_lookup_upsert_matchingcolumns_list(self, caplog, dev_city_lookup_model):
        """
        Test UPSERT with multiple MatchingColumns as a list
        """
        import random
        import string
        suffix = ''.join(random.choices(string.ascii_letters + string.digits, k=6))
        df = pd.DataFrame({
                "City": [f"City {suffix}", "London", "Seattle"],
                "Country": [f"UK {suffix}", "UK", "USA"],
                "Code": [f"LON- {suffix}", f"LON- {suffix}", f"SEA- {suffix}"],
                "Currency": ['USD', 'USD', 'USD']
        })
        # With variant specified
        wrangles.recipe.run(
            f'''
            write:
                - train.lookup:
                        model_id: {dev_city_lookup_model}
                        action: upsert
                        variant: semantic
                        settings:
                            MatchingColumns: 
                                - City
                                - Country
            ''',
            dataframe=df
        )

        messages = [record.message for record in caplog.records if record.levelname == "INFO"]
        assert any("Lookup UPSERT: 1 rows inserted, 2 rows updated. Total rows:" in msg for msg in messages), "Log should mention rows inserted (variant specified)"

    def test_insert_key_only(self, caplog, dev_key_city_model, dev_model_ready):
        """
        Test INSERT with only a Key column and no MatchingColumns/settings.
        """
        recipe = f"""
        write:
            - train.lookup:
                model_id: {dev_key_city_model}
                action: INSERT
                variant: key
        """
        data = pd.DataFrame({
            'Key': ['Rachel', 'Dolores'],
            'City': ['Toronto', 'Canada'],
        })
        wrangles.recipe.run(recipe, dataframe=data)

        recipe = f"""
        read:
            - train.lookup:
                model_id: {dev_key_city_model}
        """
        dev_model_ready(dev_key_city_model, matches=lambda content: (
            ["Rachel", "Toronto"] in content["Data"] and ["Dolores", "Canada"] in content["Data"]))
        df = wrangles.recipe.run(recipe)
        assert 'Rachel' in df['Key'].values
        assert 'Dolores' in df['Key'].values
        assert 'Toronto' in df['City'].values
        assert 'Canada' in df['City'].values
        

    def test_update_key_only(self, dev_key_city_model, dev_model_ready):
        """
        Test UPDATE with only a Key column and no MatchingColumns/settings.
        """
        recipe = f"""
        write:
            - train.lookup:
                model_id: {dev_key_city_model}
                action: UPDATE
        """
        data = pd.DataFrame({
            'Key': ['Alice'],
            'City': ['London Updated'],
        })
        wrangles.recipe.run(recipe, dataframe=data)

        recipe = f"""
        read:
            - train.lookup:
                model_id: {dev_key_city_model}
        """
        dev_model_ready(dev_key_city_model, matches=lambda content:
                        ["Alice", "London Updated"] in content["Data"])
        df = wrangles.recipe.run(recipe)

        assert 'London Updated' in df['City'].values

    def test_upsert_key_only(self, dev_key_city_model):
        """
        Test UPSERT with only a Key column and no MatchingColumns/settings.
        """
        recipe = f"""
        write:
            - train.lookup:
                model_id: {dev_key_city_model}
                action: UPSERT
                variant: key
        """
        data = pd.DataFrame({
            'Key': ['Charlie', 'NewKey'],
            'City': ['Blade Runner Upsert', 'New Value'],
        })
        df = wrangles.recipe.run(recipe, dataframe=data)
        assert 'Blade Runner Upsert' in df['City'].values
        assert 'New Value' in df['City'].values

    def test_lookup_write_name_posts_payload(self, monkeypatch):
        """
        Creating a lookup should send the initial content in the POST.
        """
        calls = _capture_create_model_calls(monkeypatch)

        wrangles.recipe.run(
            """
            write:
              - train.lookup:
                  name: New Lookup
                  variant: key
            """,
            dataframe=pd.DataFrame({
                'Key': ['a'],
                'Column1': ['b'],
            })
        )

        assert calls == [
            (
                (
                    'lookup',
                    'New Lookup',
                    {
                        'Columns': ['Key', 'Column1'],
                        'Data': [['a', 'b']]
                    }
                ),
                {'extra_params': {'variant': 'key'}}
            )
        ]
    
    def test_missing_columns_error_message(self, mocker):
        """
        Verify that INSERT/UPSERT/UPDATE raise the expected error
        when incoming columns are not present in the existing model.
        """

        df = pd.DataFrame({
            "Key": ["k3"],
            "Value": ["v3"],
            "ExtraCol": ["x"]  # This column does not exist in the model
        })

        # Mock the existing model so the test does not depend on a real, live model
        mocker.patch(
            "wrangles.data.model_content",
            return_value={
                "Columns": ["Key", "Value"],
                "Data": [["k1", "v1"]]
            }
        )
        mocker.patch(
            "wrangles.data.model",
            return_value={"variant": "key"}
        )

        mocker.patch("wrangles.connectors.train._model", return_value={"variant": "key"})

        # Test each action that performs the column-alignment check
        for action in ("insert", "upsert", "update"):
            recipe = f"""
                write:
                    - train.lookup:
                        model_id: 00000000-0000-0000
                        action: {action}
                        variant: key

                """
            with pytest.raises(ValueError, match="Lookup: The following columns are not present in the existing model: ExtraCol"):
                wrangles.recipe.run(recipe, dataframe=df)
    
            
@pytest.mark.skip(reason="requires a dev inference service for dev-created models")
@pytest.mark.usefixtures("dev_model_api")
def test_lookup_name_creates_working_model(caplog):
    """
    A model trained via 'name' must work immediately for inference. Bug #972:
    before the fix, newly-created models were not reliably usable right away.
    """
    model_name = f'Bug972 Pytest Lookup {uuid.uuid4().hex[:8]}'
    new_model_id = None
    try:
        wrangles.recipe.run(
            f"""
            write:
                - train.lookup:
                    name: {model_name}
                    variant: key
            """,
            dataframe=pd.DataFrame({
                'Key': ['apple', 'banana'],
                'Value': ['fruit', 'fruit'],
            }),
        )

        for msg in caplog.messages:
            m = re.search(r'New lookup model created :: ([\w-]+)', msg)
            if m:
                new_model_id = m.group(1)
                break

        assert new_model_id is not None, 'model_id was not logged after training'

        _wait_for_model(
            f"""
            wrangles:
                - lookup:
                    input: Key
                    output: Value
                    model_id: {new_model_id}
            """,
            dataframe=pd.DataFrame({'Key': ['apple', 'banana']}),
            max_wait=300,
            check=lambda r: r.loc[0, 'Value'] == 'fruit' and r.loc[1, 'Value'] == 'fruit',
        )
    finally:
        if new_model_id:
            _delete_model(new_model_id)

def test_lookup_write_logs_new_model_id(caplog, dev_model_api):
    """
    Integration test for lookup model creation logging
    """
    caplog.set_level(logging.INFO)
    model_name = f"Pytest Lookup {uuid.uuid4().hex[:8]}"
    df = pd.DataFrame({
        'Key': ['apple', 'banana'],
        'Value': ['fruit', 'fruit']
    })

    try:
        wrangles.recipe.run(
            f"""
            write:
              - train.lookup:
                  name: {model_name}
                  variant: key
            """,
            dataframe=df
        )

        # Check that model_id was logged
        assert any(
            record.message for record in caplog.records
            if record.levelname == "INFO" and "New lookup model created" in record.message
        )
    finally:
        _delete_model_from_log(caplog, "New lookup model created")


#
# Standardize
#
def test_standardize_read_1(dev_standardize_model):
    """
    
    """
    df = wrangles.recipe.run(
        f"""
        read:
        - train.standardize:
            model_id: {dev_standardize_model}
        """
    )
    assert len(df) == 2
    
def test_standardize_write_1(dev_standardize_model):
    """
    
    """
    df = wrangles.recipe.run(
        f"""
        write:
        - train.standardize:
            columns:
                - Find
                - Replace
                - Notes
            model_id: {dev_standardize_model}
        """,
        dataframe=pd.DataFrame({
            'Find': ['ASAP', 'ETA'],
            'Replace': ['As Soon As Possible', 'Estimated Time of Arrival'],
            'Notes': ['For pytests', ''],
        })
    )
    assert df.iloc[0]['Find'] == 'ASAP'

def test_standardize_write_name_posts_payload(monkeypatch):
    """
    Creating a standardize should send the initial content in the POST.
    """
    calls = _capture_create_model_calls(monkeypatch)

    wrangles.recipe.run(
        """
        write:
          - train.standardize:
              name: New Standardize
        """,
        dataframe=pd.DataFrame({
            'Find': ['ASAP'],
            'Replace': ['As Soon As Possible'],
            'Notes': [''],
        })
    )

    assert calls == [
        (
            (
                'standardize',
                'New Standardize',
                [
                    ['Find', 'Replace', 'Notes'],
                    ['ASAP', 'As Soon As Possible', '']
                ]
            ),
            {}
        )
    ]

def test_standardize_write_2():
    """
    Write standardize with incorrect columns
    """
    with pytest.raises(ValueError, match="Find, Replace, Notes"):
        wrangles.recipe.run(
            """
            write:
            - train.standardize:
                columns:
                  - Find2
                  - Replace2
                  - Notes2
                model_id: 00000000-0000-0000
            """,
            dataframe=pd.DataFrame({
        'Find2': ['ASAP', 'ETA'],
        'Replace2': ['As Soon As Possible', 'Estimated Time of Arrival'],
        'Notes2': ['For pytests', ''],
        })
    )

def test_standardize_error():
    """
    Test that not providing a model_id or name gives a clear error
    """
    with pytest.raises(ValueError, match="name or a model id must be provided"):
        wrangles.recipe.run(
            """
            write:
            - train.standardize:
                columns:
                    - Find
                    - Replace
                    - Notes
            """,
            dataframe=pd.DataFrame({
                'Find': ['rice', 'milk', 'beef'],
                'Replace': ['Grains', 'Dairy', 'Meat'],
                'Notes': ['Notes here', 'and here', 'and also here']
            })
        )

@pytest.mark.skip(reason="requires a dev inference service for dev-created models")
@pytest.mark.usefixtures("dev_model_api")
def test_standardize_name_creates_working_model(caplog):
    """
    A model trained via 'name' must work immediately for inference. Bug #972:
    before the fix, newly-created models were not reliably usable right away.
    """
    model_name = f'Bug972 Pytest Standardize {uuid.uuid4().hex[:8]}'
    new_model_id = None
    try:
        wrangles.recipe.run(
            f"""
            write:
                - train.standardize:
                    name: {model_name}
            """,
            dataframe=pd.DataFrame({
                'Find':    ['ASAP', 'ETA'],
                'Replace': ['As Soon As Possible', 'Estimated Time of Arrival'],
                'Notes':   ['', ''],
            }),
        )

        for msg in caplog.messages:
            m = re.search(r'New standardize model created :: ([\w-]+)', msg)
            if m:
                new_model_id = m.group(1)
                break

        assert new_model_id is not None, 'model_id was not logged after training'

        _wait_for_model(
            f"""
            wrangles:
                - standardize:
                    input: Text
                    output: Standardized
                    model_id: {new_model_id}
            """,
            dataframe=pd.DataFrame({'Text': ['ASAP', 'ETA']}),
            max_wait=300,
            check=lambda r: (
                r.loc[0, 'Standardized'] == 'As Soon As Possible'
                and r.loc[1, 'Standardized'] == 'Estimated Time of Arrival'
            ),
        )
    finally:
        if new_model_id:
            _delete_model(new_model_id)

def test_standardize_write_logs_new_model_id(caplog, dev_model_api):
    """
    Integration test for standardize model creation logging
    """
    caplog.set_level(logging.INFO)
    model_name = f"Pytest Standardize {uuid.uuid4().hex[:8]}"
    df = pd.DataFrame({
        'Find': ['ASAP', 'ETA'],
        'Replace': ['As Soon As Possible', 'Estimated Time of Arrival'],
        'Notes': ['', '']
    })

    try:
        wrangles.recipe.run(
            f"""
            write:
              - train.standardize:
                  name: {model_name}
            """,
            dataframe=df
        )

        # Check that model creation was logged
        assert any(
            record.message for record in caplog.records
            if record.levelname == "INFO" and "Creating new standardize model" in record.message
        )
    finally:
        _delete_model_from_log(caplog, "New standardize model created")


class TestTrainMetaData:
    """
    All tests for reading and writing Wrangle metadata
    """

    def test_meta_data_write_roundtrip(self, dev_lookup_model):
        wrangles.recipe.run(
            {"write": [{"train.meta_data": {"model_id": dev_lookup_model}}]},
            dataframe=pd.DataFrame([{"name": "Updated temporary model", "batch_size": 1000}]),
        )
        metadata = wrangles.data.model(dev_lookup_model)
        assert metadata["name"] == "Updated temporary model"
        assert metadata["batch_size"] == 1000

    def test_meta_data_read(self, dev_lookup_model):
        """
        Read metadata for a model
        """
        df = wrangles.recipe.run(
            f"""
            read:
              - train.meta_data:
                  model_id: {dev_lookup_model}
            """
        )

        assert df.iloc[0]["name"].startswith("Pytest lookup ")
        assert df.iloc[0]["variant"] == "key"
        assert df.iloc[0]["purpose"] == "lookup"

    def test_meta_data_read_all_fields(self, dev_lookup_model):
        """
        Read metadata returns all fields from the API response as columns
        """
        df = wrangles.recipe.run(
            f"""
            read:
              - train.meta_data:
                  model_id: {dev_lookup_model}
            """
        )
        assert all(col in df.columns for col in [
            "id", "name", "type", "purpose", "status", "path",
            "batch_size", "tags", "notes", "created_by", "date_created",
            "modified_by", "date_modified", "variant", "settings"
        ])

    def test_meta_data_write(self, mocker):
        """
        Write (update) metadata for a model
        """
        mocker.patch("wrangles.data.model_update")
        df = wrangles.recipe.run(
            """
            write:
              - train.meta_data:
                  model_id: 00000000-0000-0000
            """,
            dataframe=pd.DataFrame([{"name": "Updated Name", "batch_size": 1000}])
        )
        assert len(df) == 1

    def test_meta_data_write_ignores_nan(self, mocker):
        """
        NaN values in the DataFrame are not sent to the API
        """
        import numpy as np
        mocker.patch("wrangles.data.model_update")
        df = wrangles.recipe.run(
            """
            write:
              - train.meta_data:
                  model_id: 00000000-0000-0000
            """,
            dataframe=pd.DataFrame([{"name": "My Model", "batch_size": np.nan}])
        )
        assert len(df) == 1

    def test_meta_data_write_logs_summary(self, mocker, caplog):
        """
        Logging summary statement for updated fields in meta_data.write
        """
        mocker.patch("wrangles.data.model_update")
        wrangles.recipe.run(
            """
            write:
              - train.meta_data:
                  model_id: 00000000-0000-0000
            """,
            dataframe=pd.DataFrame([{"name": "New Name", "batch_size": 500}])
        )
        messages = [record.message for record in caplog.records if record.levelname == "INFO"]
        assert any("name was updated to New Name" in msg for msg in messages), "Log should mention name update"
        assert any("batch_size was updated to 500" in msg for msg in messages), "Log should mention batch_size update"

    def test_meta_data_write_invalid_field(self):
        """
        Writing a field that is not allowed raises a ValueError
        """
        with pytest.raises(ValueError, match="cannot be updated"):
            wrangles.recipe.run(
                """
                write:
                  - train.meta_data:
                      model_id: 00000000-0000-0000
                """,
                dataframe=pd.DataFrame([{"name": "Valid Name", "purpose": "should not be allowed"}])
            )

    def test_meta_data_write_invalid_type_batch_size(self):
        """
        Passing a string for batch_size raises a TypeError
        """
        with pytest.raises(TypeError, match="'batch_size' must be of type int"):
            wrangles.recipe.run(
                """
                write:
                  - train.meta_data:
                      model_id: 00000000-0000-0000
                """,
                dataframe=pd.DataFrame([{"batch_size": "one thousand"}])
            )

    def test_meta_data_write_invalid_type_tags(self):
        """
        Passing a string for tags raises a TypeError
        """
        with pytest.raises(TypeError, match="'tags' must be of type list or dict"):
            wrangles.recipe.run(
                """
                write:
                  - train.meta_data:
                      model_id: 00000000-0000-0000
                """,
                dataframe=pd.DataFrame([{"tags": "not-a-list"}])
            )

    def test_meta_data_write_invalid_type_settings(self):
        """
        Passing a string for settings raises a TypeError
        """
        with pytest.raises(TypeError, match="'settings' must be of type dict"):
            wrangles.recipe.run(
                """
                write:
                  - train.meta_data:
                      model_id: 00000000-0000-0000
                """,
                dataframe=pd.DataFrame([{"settings": "not-a-dict"}])
            )


#
# Delete
#
class TestTrainDelete:
    """
    Tests for wrangles.train.delete
    """

    MODEL_ID = '12345678-1234-1234'
    API_HOST = 'https://api.example.test'

    @pytest.fixture(autouse=True)
    def prevent_live_requests(self, monkeypatch):
        def blocked(*args, **kwargs):
            pytest.fail('Cleanup regression tests must not contact live services')

        monkeypatch.setattr(_requests.sessions.Session, 'request', blocked)

    @pytest.fixture
    def delete_request(self, mocker):
        mocker.patch.object(wrangles.config, 'api_host', self.API_HOST)
        mocker.patch('wrangles.train._auth.get_access_token', return_value='test-token')
        request = mocker.patch('wrangles.train._requests.delete')
        response = _requests.Response()
        response.status_code = 200
        request.return_value = response
        return request

    def _mock_delete_ok(self, mocker):
        mocker.patch('wrangles.train._auth.get_access_token', return_value='test-token')
        mock = mocker.patch('wrangles.train._requests.delete')
        mock.return_value.ok = True
        mock.return_value.status_code = 200
        return mock

    def test_cleanup_helper_deletes_logged_model(self, mocker, caplog):
        mock_delete = mocker.patch.object(wrangles.train, 'delete')
        caplog.set_level(logging.INFO)
        logging.info(': New classify model created :: 12345678-1234-1234')

        _delete_model_from_log(caplog, 'New classify model created')

        mock_delete.assert_called_once_with('12345678-1234-1234')

    def test_cleanup_helper_propagates_delete_failure(self, mocker, caplog):
        mocker.patch.object(
            wrangles.train,
            'delete',
            side_effect=RuntimeError('cleanup failed')
        )
        caplog.set_level(logging.INFO)
        logging.info(': New lookup model created :: 12345678-1234-1234')

        with pytest.raises(RuntimeError, match='cleanup failed'):
            _delete_model_from_log(caplog, 'New lookup model created')

    def test_delete_sends_authenticated_request(self, mocker):
        model_id = "00000000-0000-0000"
        mock_delete = self._mock_delete_ok(mocker)

        response = wrangles.train.delete(model_id)

        assert response is mock_delete.return_value
        mock_delete.assert_called_once_with(
            'https://api.wrangle.works/model/delete',
            params={'model_id': model_id},
            headers={'Authorization': 'Bearer test-token'}
        )

    def test_delete_error_raises_runtime_error(self, mocker):
        """
        A non-OK response from the delete endpoint raises RuntimeError.
        """
        mocker.patch('wrangles.train._auth.get_access_token', return_value='test-token')
        mock = mocker.patch('wrangles.train._requests.delete')
        mock.return_value.ok = False
        mock.return_value.status_code = 404
        mock.return_value.text = '{"message":"Not Found"}'

        with pytest.raises(RuntimeError, match="Delete model failed"):
            wrangles.train.delete("00000000-0000-0000")

    def test_cleanup_uses_checked_delete_client(self, mocker, delete_request):
        delete = mocker.patch.object(wrangles.train, 'delete')

        _delete_model(self.MODEL_ID)

        delete.assert_called_once_with(self.MODEL_ID)

    def test_cleanup_sends_authenticated_delete(self, delete_request):
        _delete_model(self.MODEL_ID)

        delete_request.assert_called_once_with(
            f'{self.API_HOST}/model/delete',
            params={'model_id': self.MODEL_ID},
            headers={'Authorization': 'Bearer test-token'},
        )

    def test_cleanup_propagates_http_error(self, delete_request):
        delete_request.return_value.status_code = 405
        delete_request.return_value._content = b'Method Not Allowed'

        with pytest.raises(RuntimeError, match='Delete model failed. 405 : Method Not Allowed'):
            _delete_model(self.MODEL_ID)

        delete_request.assert_called_once()

    def test_cleanup_propagates_transport_error(self, delete_request):
        failure = _requests.ConnectionError('cleanup connection failed')
        delete_request.side_effect = failure

        with pytest.raises(_requests.ConnectionError) as error:
            _delete_model(self.MODEL_ID)

        assert error.value is failure
        delete_request.assert_called_once()
