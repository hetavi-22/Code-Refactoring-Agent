"""
Auto-generated regression test.

Proves get_active_loans_with_borrower() (the migrated, GraphQL-based version) produces
the SAME output as the original SQL-based version, loaded from the
.bak backup left behind by the migration. If this test ever fails, the
migration has silently diverged from the original behavior.
"""

import importlib.util
import os
from importlib.machinery import SourceFileLoader


def _load_function(file_path, function_name):
    # Explicit SourceFileLoader, not extension-based guessing -- a
    # ".bak" file isn't a suffix Python's import machinery recognizes
    # as source code by default, even though the content is valid Python.
    loader = SourceFileLoader("_mod", file_path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return getattr(module, function_name)


def test_get_active_loans_with_borrower_matches_original():
    here = os.path.dirname(__file__)
    original_fn = _load_function(os.path.join(here, "repository.py.bak"), "get_active_loans_with_borrower")
    migrated_fn = _load_function(os.path.join(here, "repository.py"), "get_active_loans_with_borrower")

    original_result = original_fn()
    migrated_result = migrated_fn()

    assert migrated_result == original_result, (
        f"Migrated output does not match original.\n"
        f"Original: {original_result}\n"
        f"Migrated: {migrated_result}"
    )
