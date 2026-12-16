# Scan directory of Python source files and find candidate SQL queries

import ast
import os
import sys
from dataclasses import dataclass

SQL_KEYWORDS = ("SELECT", "INSERT", "UPDATE", "DELETE")
EXCLUDED_DIRS = {"venv", ".venv", "env", "__pycache__", ".git", "node_modules"}


@dataclass
class DiscoveredQuery:
    file_path: str
    line_number: int
    end_line_number: int
    variable_name: str | None
    query_text: str
    enclosing_function_name: str | None
    function_start_line: int | None
    function_end_line: int | None


def _looks_like_sql(text: str) -> bool:
    stripped = text.strip().upper()
    return any(stripped.startswith(kw) for kw in SQL_KEYWORDS)

def _find_executing_function_node(tree: ast.AST, variable_name:str | None):
    # Find the function that uses the SQL query
    if variable_name is None:
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == variable_name and isinstance(node.ctx, ast.Load):
            # Walk up the tree to find the enclosing function
            current = getattr(node, "parent", None)
            while current is not None:
                if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    return current
                current = getattr(current, "parent", None)
    return None


def _scan_file(file_path: str) -> list[DiscoveredQuery]:
    with open(file_path, "r") as f:
        source = f.read()

    try:
        tree = ast.parse(source, filename=file_path)
    except SyntaxError:
        return []  

    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            child.parent = node

    found: list[DiscoveredQuery] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            value = node.value.value
            if isinstance(value, str) and _looks_like_sql(value):
                target = node.targets[0]
                var_name = target.id if isinstance(target, ast.Name) else None
                function_node = _find_executing_function_node(tree, var_name)
                found.append(
                    DiscoveredQuery(
                        file_path=file_path,
                        line_number=node.lineno,
                        end_line_number=node.end_lineno,
                        variable_name=var_name,
                        query_text=value,
                        enclosing_function_name=function_node.name if function_node else None,
                        function_start_line=function_node.lineno if function_node else None,
                        function_end_line=function_node.end_lineno if function_node else None,
                    )
                )
    return found


def discover_sql_queries(root_dir: str) -> list[DiscoveredQuery]:
    # Recursively scan the directory for Python files and find SQL queries
    results: list[DiscoveredQuery] = []
    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS]
        for filename in filenames:
            if filename.endswith(".py"):
                full_path = os.path.join(dirpath, filename)
                results.extend(_scan_file(full_path))
    return results


if __name__ == "__main__":
    target_dir = sys.argv[1] if len(sys.argv) > 1 else "."
    queries = discover_sql_queries(target_dir)

    print(f"Found {len(queries)} candidate SQL quer{'y' if len(queries)==1 else 'ies'}:\n")
    for q in queries:
        print(f"{q.file_path}:{q.line_number}  (variable: {q.variable_name}), executed in function: {q.enclosing_function_name}")
        print(q.query_text.strip())
        print("-" * 60)