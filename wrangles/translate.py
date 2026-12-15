"""
Functions to translate text
"""
from typing import Union as _Union
import logging as _logging
from . import config as _config
from . import batching as _batching
from . import api_config as _api_config
from .api_config.parameters import RESERVED as _RESERVED


def translate(
    input: _Union[str, list],
    target_language: str,
    source_language: str = 'AUTO',
    case: str = None,
    **kwargs
) -> _Union[str, list]:
    """
    Translate text
    The hosted service resolves the DeepL credential for the signed-in account.

    :param input: A string or list of strings to be translated.
    :param target_language: A two letter code for the target language. For codes see: https://www.deepl.com/docs-api/translating-text/
    :param source_language: (Optional) Source language. DeepL detects it when omitted.
    :params case: (Optional) Allow changing the case of the input prior to translation. lower, upper or title
    :return: A translated string or list of strings corresponding to the input 
    """

    source_dict = {
        'Auto': 'AUTO',
        'AUTO': 'AUTO',
        'Bulgarian': 'BG',
        'Chinese': 'ZH',
        'Czech': 'CS',
        'Danish': 'DA',
        'Dutch': 'NL',
        'English': 'EN',
        'Estonian': 'ET',
        'Finnish': 'FI',
        'French': 'FR',
        'German': 'DE',
        'Greek': 'EL',
        'Hungarian': 'HU',
        'Italian': 'IT',
        'Japanese': 'JA',
        'Latvian': 'LV',
        'Lithuanian': 'LT',
        'Polish': 'PL',
        'Portuguese': 'PT',
        'Romanian': 'RO',
        'Russian': 'RU',
        'Slovak': 'SK',
        'Slovenian': 'SL',
        'Spanish': 'ES',
        'Swedish': 'SV'
        }
    
    target_dict = {
        'Bulgarian': 'BG',
        'Chinese': 'ZH',
        'Czech': 'CS',
        'Danish': 'DA',
        'Dutch': 'NL',
        'English': 'EN-GB',
        'English (American)': 'EN-US',
        'English (British)': 'EN-GB',
        'Estonian': 'ET',
        'Finnish': 'FI',
        'French': 'FR',
        'German': 'DE',
        'Greek': 'EL',
        'Hungarian': 'HU',
        'Italian': 'IT',
        'Japanese': 'JA',
        'Latvian': 'LV',
        'Lithuanian': 'LT',
        'Polish': 'PL',
        'Portuguese': 'PT-PT',
        'Portuguese (Brazilian)': 'PT-BR',
        'Romanian': 'RO',
        'Russian': 'RU',
        'Slovak': 'SK',
        'Slovenian': 'SL',
        'Spanish': 'ES',
        'Swedish': 'SV',
        }

    if source_language in source_dict.keys():
        source_language = source_dict.get(source_language)
    if target_language in target_dict.keys():
        target_language = target_dict.get(target_language)

    if isinstance(input, str): 
        json_data = [input]
    elif isinstance(input, list):
        json_data = input
    else:
        raise TypeError('Invalid input data provided. The input must be either a string or a list of strings.')

    if case == 'lower':
        json_data = [val.lower() for val in json_data]
    elif case == 'upper':
        json_data = [val.upper() for val in json_data]
    elif case == 'title':
        json_data = [val.title() for val in json_data]

    # Historical camel-case gateway options take precedence over the positional arguments.
    target_language = kwargs.pop('targetLanguage', target_language)
    source_language = kwargs.pop('sourceLanguage', source_language)
    provider = kwargs.pop('provider', None)
    api = kwargs.pop('api', None)
    if _RESERVED.intersection(key.lower() for key in kwargs):
        raise ValueError("Reserved authentication, transport or runtime field in Translate options.")
    # An omitted gateway target historically selected British English.
    if target_language is None:
        target_language = 'EN-GB'
    language_kwargs = {'target_language': target_language}
    if source_language is not None:
        language_kwargs['source_language'] = source_language
    resolved = _api_config.resolve('translate', provider=provider, api=api, parameters=language_kwargs)
    resolved.warn_if_deprecated()
    source = resolved.parameters.get('source_language')
    target = resolved.parameters['target_language']
    _logging.info(f": Translating {len(json_data)} records :: {source} -> {target}")
    url = f'{_config.api_host}/wrangles/translate'
    params = {
        'provider': resolved.choice.provider,
        'api': resolved.choice.api,
        'responseFormat': kwargs.get('responseFormat', 'array'),
        'targetLanguage': target,
        'sourceLanguage': source,
    }
    batch_size = 60

    results = _batching.batch_api_calls(url, params, json_data, batch_size)

    if isinstance(input, str): results = results[0]

    return results
