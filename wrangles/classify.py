"""
Functions to classify information.
"""
from typing import Union as _Union
import ast as _ast
import json as _json
import logging as _logging
from . import config as _config
from . import data as _data
from . import batching as _batching


def _mask_parameters(params):
    """Use body masks for full paths and query masks for top-level categories."""
    masks = {}
    for field in ("mask_positive", "mask_negative"):
        targets = params.pop(field, None)
        if isinstance(targets, str):
            targets = targets.strip()
            if targets in ("", "None"):
                continue
            if targets.startswith(("[", "(", "{")):
                try:
                    targets = _json.loads(targets)
                except _json.JSONDecodeError:
                    try:
                        targets = _ast.literal_eval(targets)
                    except (ValueError, SyntaxError) as error:
                        raise ValueError(f"{field} must contain category names or full paths") from error
            else:
                targets = [targets]
        if targets is None:
            continue
        if not isinstance(targets, (list, tuple, set)) or not all(
            isinstance(target, str) and target.strip() for target in targets
        ):
            raise ValueError(f"{field} must contain category names or full paths")
        if targets:
            masks[field] = list(targets)

    if len(masks) > 1:
        raise ValueError("Specify either mask_positive or mask_negative")
    if any(">>" in target for targets in masks.values() for target in targets):
        # A mask with a leaf path can also contain L1 names. Send the whole mask
        # in the body so the classifier can expand each L1 to its descendant leaves.
        return masks
    params.update({field: _json.dumps(targets) for field, targets in masks.items()})
    return {}


def classify(
    input: _Union[str, list],
    model_id: str,
    **kwargs
) -> _Union[str, list]:
    """
    Predict which category an input belongs to.
    Requires WrangleWorks Account and Subscription.

    :param input: A string or list of strings to be classified.
    :param model_id: The model to be used to predict the class.
    :param mask_positive: Categories to include for models with leaf_masks_in_body enabled.
    :param mask_negative: Categories to exclude for models with leaf_masks_in_body enabled.
    :return: A string or list of prediction corresponding to the input.
    """
    if isinstance(input, str): 
        json_data = [input]
    elif isinstance(input, list):
        json_data = input
    else:
        raise TypeError('Invalid input data provided. The input must be either a string or a list of strings.')
    
    # If the Model Id is not appropriate, raise error (Only for Recipes)
    if isinstance(model_id, dict):
        raise ValueError('Incorrect model_id type.\nIf using Recipe, may be missing "${ }" around value')
        
    # Checking to see if GUID format is correct
    if [len(x) for x in model_id.split('-')] != [8, 4, 4]:
        raise ValueError('Incorrect or missing values in model_id. Check format is XXXXXXXX-XXXX-XXXX')
    
    # Alter variable to match API
    if 'include_confidence' in kwargs:
        kwargs['includeConfidence'] = kwargs.pop('include_confidence')
       
    url = f'{_config.api_host}/wrangles/classify'
    params = {'responseFormat': 'array', 'model_id': model_id, **kwargs}
    model_properties = _data.model(model_id)
    # If model_id format is correct but no mode_id exists
    if model_properties.get('message', None) == 'error': raise ValueError('Incorrect model_id.\nmodel_id may be wrong or does not exists')
    batch_size = model_properties['batch_size'] or 5000

    # Using model_id in wrong function
    purpose = model_properties['purpose']
    if purpose != 'classify':
        raise ValueError(f'Using {purpose} model_id {model_id} in a classify function.')

    _logging.info(f": Classifying input :: model_id :: {model_id}, record_count :: {len(json_data)}")
    settings = model_properties.get("settings")
    if isinstance(settings, dict) and settings.get("leaf_masks_in_body") is True:
        mask_body = _mask_parameters(params)
        results = _batching.batch_api_calls(url, params, json_data, batch_size, body_params=mask_body)
    else:
        results = _batching.batch_api_calls(url, params, json_data, batch_size)

    if isinstance(input, str):
        results = results[0]

    return results
