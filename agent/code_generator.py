# Replace legacy SQL-based functions with GraphQL-based equivalents
# using the confirmed mappings and field access paths to flatten the nested GraphQL response back into the same flat dict shape the original SQL returned.
import os


def _access_expr(var_name: str, path: list[str]) -> str:
    # Builds a Python expression string that navigates a nested dict following `path`
    expr = var_name
    for segment in path:
        expr += f'["{segment}"]'
    return expr


def _build_variables_dict(filters: list[dict]) -> dict[str, str]:
    # Builds a dict of GraphQL query variables from the parsed SQL query's filters
    variables: dict[str, str] = {}
    for f in filters:
        _, column_name = f["table_column"].split(".", 1)
        variables[column_name] = f["value"]
    return variables


def generate_supporting_declarations(graphql_query: str, original_sql: str) -> str:
    # Replaces original SQL with GraphQL query at the exact original line range
    # Keeps original SQL as comment

    commented_sql = "\n".join(f"# {line}" for line in original_sql.strip().splitlines())
    return f'''# MIGRATED: originally a raw SQL query, replaced by the GraphQL query below. Original SQL kept for reference.
{commented_sql}

GRAPHQL_QUERY = """
{graphql_query}
"""


def _safe_int(value):
    # Converts value to int if required, otherwise returns value unchanged
    try:
        return int(value)
    except (TypeError, ValueError):
        return value'''



def generate_migrated_function_code(function_name: str,  confirmed_mappings: list[dict], field_access_paths: dict[str, list[str]], 
    parsed_query_filters: list[dict],schema_types: list[dict], root_type: str, query_field: str) -> str:
    # Returns the only replacement function definition for the legacy file
    # with imports, GraphQL query constant, original SQL as comment for reference, and migrated function itself

    # Get root type in camelcase
    loop_var = root_type[0].lower() + root_type[1:] if root_type else "item"

    # Check each mapped field's underlying GraphQL scalar type
    field_type_lookup: dict[tuple[str, str], str] = {
        (t["type_name"], f["name"]): f["type_name"]
        for t in schema_types
        for f in t["fields"]
    }


    flatten_lines = []
    for m in confirmed_mappings:
        key = f"{m['db_table']}.{m['db_column']}"
        path = field_access_paths.get(key)
        if path is None:
            continue
        access = _access_expr(loop_var, path)

        underlying_type = field_type_lookup.get((m["graphql_type"], m["graphql_field"]))
        if underlying_type == "ID":
            access = f"_safe_int({access})"

        flatten_lines.append(f'            "{m["db_column"]}": {access},')
    flatten_body = "\n".join(flatten_lines)

    variables_dict = _build_variables_dict(parsed_query_filters)

    return f'''def {function_name}() -> list[dict]:
    # MIGRATED: runs the GraphQL query instead of the original SQL
    # flattens nested GraphQL response into flat dict shape like original SQL
    result = graphql_client.execute(GRAPHQL_QUERY, variables={variables_dict})
    records = result["data"]["{query_field}"]

    flattened_records = []
    for {loop_var} in records:
        flattened_records.append({{
{flatten_body}
        }})
    return flattened_records'''

def _ensure_required_imports(lines: list[str]) -> list[str]:
    # Ensures that the required imports for GraphQL client are present
    full_text = "".join(lines)

    if "import graphql_client" in full_text:
        return lines

    needed = []
    if "import os" not in full_text:
        needed.append("import os\n")
    if "import sys" not in full_text:
        needed.append("import sys\n")
    needed.append('sys.path.append(os.path.join(os.path.dirname(__file__), "..", "mock_api"))\n')
    needed.append("import graphql_client  # noqa: E402\n")

    last_import_idx = -1
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("import") or stripped.startswith("from"):
            last_import_idx = i
        elif stripped and not stripped.startswith("#") and last_import_idx != -1:
            break

    insert_at = last_import_idx + 1 if last_import_idx != -1 else 0
    return lines[:insert_at] + needed + lines[insert_at:]

def apply_migration(file_path: str, sql_start_line: int, sql_end_line: int, function_start_line: int, 
    function_end_line: int, graphql_declarations: str, new_code: str) -> str:
    # Writes new_code to file_path, after backing up the original file
    # Returns the backup file's path
    backup_path = file_path + ".bak"

    if os.path.exists(backup_path):
        with open(backup_path, "r") as f:
            original_lines = f.readlines()
    else:
        with open(file_path, "r") as f:
            original_lines = f.readlines()
        with open(backup_path, "w") as f:
            f.writelines(original_lines)

    if sql_end_line > function_start_line:
        raise ValueError(
            "Unexpected layout: SQL assignment does not come before the executing function in this file."
            "Flagging for manual migration."
        )

    sql_start_idx = sql_start_line - 1
    sql_end_idx = sql_end_line
    func_start_idx = function_start_line - 1
    func_end_idx = function_end_line

    new_lines = (
        original_lines[:sql_start_idx]
        + [graphql_declarations + "\n"]
        + original_lines[sql_end_idx:func_start_idx]
        + [new_code + "\n"]
        + original_lines[func_end_idx:]
    )

    new_lines = _ensure_required_imports(new_lines)

    if new_lines and not new_lines[-1].endswith("\n"):
        new_lines[-1] = new_lines[-1] + "\n"

    with open(file_path, "w") as f:
        f.writelines(new_lines)

    return backup_path


if __name__ == "__main__":

    fixture_original_sql = """
    SELECT l.loan_id, l.orig_upb, l.status, b.first_name, b.last_name, b.ssn
    FROM loans l
    JOIN borrowers b ON l.borrower_id = b.id
    WHERE l.status = 'active'
    """

    fixture_graphql_query = (
        "query MigratedLoanQuery {\n"
        '  loans(filter: { loanStatus: "active" }) {\n'
        "    loanId\n"
        "    originalUnpaidPrincipalBalance\n"
        "    loanStatus\n"
        "    borrower {\n"
        "      firstName\n"
        "      lastName\n"
        "      ssn\n"
        "    }\n"
        "  }\n"
        "}"
    )

    fixture_confirmed_mappings = [
        {"db_table": "loans", "db_column": "loan_id", "graphql_type": "Loan", "graphql_field": "loanId"},
        {"db_table": "loans", "db_column": "orig_upb", "graphql_type": "Loan", "graphql_field": "originalUnpaidPrincipalBalance"},
        {"db_table": "loans", "db_column": "status", "graphql_type": "Loan", "graphql_field": "loanStatus"},
        {"db_table": "borrowers", "db_column": "first_name", "graphql_type": "Borrower", "graphql_field": "firstName"},
        {"db_table": "borrowers", "db_column": "last_name", "graphql_type": "Borrower", "graphql_field": "lastName"},
        {"db_table": "borrowers", "db_column": "ssn", "graphql_type": "Borrower", "graphql_field": "ssn"},
    ]

    fixture_field_access_paths = {
        "loans.loan_id": ["loanId"],
        "loans.orig_upb": ["originalUnpaidPrincipalBalance"],
        "loans.status": ["loanStatus"],
        "borrowers.first_name": ["borrower", "firstName"],
        "borrowers.last_name": ["borrower", "lastName"],
        "borrowers.ssn": ["borrower", "ssn"],
    }

    fixture_parsed_query_filters = [
        {"table_column": "l.status", "operator": "=", "value": "active"}
    ]

    fixture_schema_types = [
        {
            "type_name": "Loan",
            "fields": [
                {"name": "loanId", "type_name": "ID", "is_list": False, "is_required": True},
                {"name": "originalUnpaidPrincipalBalance", "type_name": "Float", "is_list": False, "is_required": True},
                {"name": "loanStatus", "type_name": "String", "is_list": False, "is_required": True},
                {"name": "borrower", "type_name": "Borrower", "is_list": False, "is_required": True},
            ],
        },
        {
            "type_name": "Borrower",
            "fields": [
                {"name": "id", "type_name": "ID", "is_list": False, "is_required": True},
                {"name": "firstName", "type_name": "String", "is_list": False, "is_required": True},
                {"name": "lastName", "type_name": "String", "is_list": False, "is_required": True},
                {"name": "ssn", "type_name": "String", "is_list": False, "is_required": True},
            ],
        },
    ]

    declarations = generate_supporting_declarations(fixture_graphql_query, fixture_original_sql)

    code = generate_migrated_function_code(
        function_name="get_active_loans_with_borrower",
        confirmed_mappings=fixture_confirmed_mappings,
        field_access_paths=fixture_field_access_paths,
        parsed_query_filters=fixture_parsed_query_filters,
        schema_types=fixture_schema_types,
        root_type="Loan",
        query_field="loans",
    )


    print("=== Generated replacement code ===\n")
    print(code)