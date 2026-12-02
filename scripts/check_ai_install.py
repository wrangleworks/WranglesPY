"""Smoke-test the installed AI and search packages with python -I scripts/check_ai_install.py."""

import json
import sys
from importlib import import_module
from importlib.metadata import distribution
from pathlib import Path

import wrangles
import wrangles.ai_cache as legacy_cache
from wrangles import recipe_wrangles
from wrangles.ai import cache
from wrangles.api_config import load_snapshot


def main():
    installed = distribution("wrangles")
    installed_init = installed.locate_file("wrangles/__init__.py")
    assert Path(wrangles.__file__).resolve() == Path(installed_init).resolve()
    config_dir = installed.locate_file("external_api_config")
    snapshot = load_snapshot(config_dir / "external_api_registry.yml")
    assert snapshot.source == "packaged"
    catalog = json.loads((config_dir / "external_api_catalog.json").read_bytes())
    assert catalog["configuration"] == {"source": "packaged", "version": snapshot.version, "revision": snapshot.revision}
    assert catalog["schema_version"] == snapshot.version
    assert catalog["package_version"] == installed.version
    assert legacy_cache is cache

    frame = wrangles.DataFrame({"Text": []})
    accessor = frame.wrangles.ai
    names = ("choose", "score", "true_false", "decisions", "answers", "agent", "skill")
    for namespace in (wrangles.ai, recipe_wrangles.ai, accessor):
        for name in names:
            assert callable(getattr(namespace, name)), name

    result = accessor.agent(input="Text", instructions="Count occurrences.",
                            output={"Count": {"type": "integer"}})
    assert list(result.columns) == ["Text", "Count"]
    assert result["Count"].dtype == "int64"
    assert "copilot" not in sys.modules
    installed_search = installed.locate_file("wrangles/search/__init__.py")
    assert Path(wrangles.search.__file__).resolve() == Path(installed_search).resolve()
    for old, new in (
        ("_ai_mode", "_ai_mode"),
        ("_search_ai_content", "_content"),
        ("_prompt_template", "_prompt_template"),
    ):
        assert import_module(f"wrangles.{old}") is import_module(f"wrangles.search.{new}")
    assert wrangles.search.ai_mode(" ")["ai_mode_metadata"]["status"] == "Skipped"
    result = wrangles.recipe.run(
        {"wrangles": [{"search.ai_mode": {
            "queries": "query", "id": "ID", "output": ["body", "metadata"],
        }}]}, dataframe=wrangles.DataFrame({"query": [""], "ID": [1]}),
        variables={"applied_permission_group": None},
    )
    assert result["body"].tolist() == [""]
    assert result["metadata"].iloc[0]["status"] == "Skipped"
    print(f"Verified AI and search entry points from {wrangles.__file__}")


if __name__ == "__main__":
    main()
