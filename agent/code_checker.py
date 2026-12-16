# Verify lint, compile/run, output equivalence

import importlib.util
import os
import subprocess
import sys
from importlib.machinery import SourceFileLoader


def run_lint(file_path: str) -> dict:
    # Runs flake8 on file_path. Returns {"passed": bool, "output": str}
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "flake8", "--max-line-length=119", file_path],
            capture_output=True,
            text=True,
            timeout=30,
        )
        return {"passed": proc.returncode == 0, "output": proc.stdout + proc.stderr}
    except FileNotFoundError:
        return {"passed": False, "output": "flake8 not installed -- run `pip install flake8`."}
    except Exception as e:
        return {"passed": False, "output": str(e)}


def run_pytest(test_dir: str) -> dict:
    # Runs pytest against test_dir. Returns {"passed": bool, "output": str}
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", test_dir],
            capture_output=True,
            text=True,
            timeout=60,
        )
        return {"passed": proc.returncode == 0, "output": proc.stdout + proc.stderr}
    except FileNotFoundError:
        return {"passed": False, "output": "pytest not installed -- run `pip install pytest`."}
    except Exception as e:
        return {"passed": False, "output": str(e)}


def _load_function_from_file(file_path: str, function_name: str):
    
    loader = SourceFileLoader("_loaded_module", file_path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return getattr(module, function_name)


def run_equivalence_check(migrated_file_path: str, backup_file_path: str, function_name: str) -> dict:

    try:
        original_fn = _load_function_from_file(backup_file_path, function_name)
        migrated_fn = _load_function_from_file(migrated_file_path, function_name)
    except Exception as e:
        return {"passed": False, "output": f"Could not load functions to compare: {e}"}

    try:
        original_result = original_fn()
        migrated_result = migrated_fn()
    except Exception as e:
        return {"passed": False, "output": f"Error running functions: {e}"}

    if original_result == migrated_result:
        return {
            "passed": True,
            "output": f"MATCH: {len(original_result)} row(s), identical output.",
        }

    return {
        "passed": False,
        "output": (
            f"MISMATCH.\nOriginal:  {original_result}\nMigrated:  {migrated_result}"
        ),
    }


def generate_equivalence_test_code(function_name: str, migrated_filename: str, backup_filename: str) -> str:

    return f'''"""
Auto-generated regression test.

Proves {function_name}() (the migrated, GraphQL-based version) produces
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


def test_{function_name}_matches_original():
    here = os.path.dirname(__file__)
    original_fn = _load_function(os.path.join(here, "{backup_filename}"), "{function_name}")
    migrated_fn = _load_function(os.path.join(here, "{migrated_filename}"), "{function_name}")

    original_result = original_fn()
    migrated_result = migrated_fn()

    assert migrated_result == original_result, (
        f"Migrated output does not match original.\\n"
        f"Original: {{original_result}}\\n"
        f"Migrated: {{migrated_result}}"
    )
'''


if __name__ == "__main__":
    # Test the equivalence-check machinery directly against our migrated file and its .bak backup 
    legacy_dir = os.path.join(os.path.dirname(__file__), "..", "legacy_app")
    migrated_path = os.path.join(legacy_dir, "repository.py")
    backup_path = os.path.join(legacy_dir, "repository.py.bak")

    if not os.path.exists(backup_path):
        print(f"No backup found at {backup_path} -- run Phase 7 (graph.py) first.")
    else:
        result = run_equivalence_check(
            migrated_path, backup_path, "get_active_loans_with_borrower"
        )
        print("=== Equivalence check ===")
        print(f"Passed: {result['passed']}")
        print(result["output"])

        test_code = generate_equivalence_test_code(
            "get_active_loans_with_borrower", "repository.py", "repository.py.bak"
        )
        print("\n=== Generated pytest test file ===\n")
        print(test_code)