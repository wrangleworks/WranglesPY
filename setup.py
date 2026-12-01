from setuptools import find_packages, setup

# read the contents of the README file
from pathlib import Path
long_description = (Path(__file__).parent / "README.md").read_text()

# Get the contents of the requirements file
with open('requirements.txt') as f:
    requirements = f.readlines()

setup(
    name = 'wrangles',
    packages = [*find_packages(include=('wrangles', 'wrangles.*')), 'external_api_config'],
    package_data = {
        'external_api_config': ['external_api_registry.yml', 'external_api_catalog.json']
    },
    description = 'Wrangle your data into shape with AI',
    long_description = long_description,
    long_description_content_type = 'text/markdown',
    license_files = ('LICENSE',),
    license = 'Apache License 2.0',
    classifiers = [
        'Programming Language :: Python :: 3',
        'Programming Language :: Python :: 3.11',
        'Programming Language :: Python :: 3.12',
        'Programming Language :: Python :: 3.13',
        'Programming Language :: Python :: 3.14',
        'License :: OSI Approved :: Apache Software License',
        'Operating System :: OS Independent'
    ],
    python_requires = '>=3.11',
    version = '1.20.5',
    url = 'https://github.com/wrangleworks/WranglesPy',
    author = 'WrangleWorks',
    author_email = 'eric@wrangleworks.com',
    keywords = ['data','wrangling'],
    install_requires = requirements,
    extras_require = {'agent': ['microsoft-copilot-sdk==2.0.3']},
    entry_points ={
        'console_scripts': ['wrangles.recipe = wrangles.console:recipe',
                            'wrangles-api-catalog = wrangles.api_config.catalog:main']
    },
    project_urls = {
        'Bug Tracker': 'https://github.com/wrangleworks/WranglesPy/issues',
        'Documentation': 'https://wrangles.io/python',
        'Source Code': 'https://github.com/wrangleworks/WranglesPy',
    }
)
