# Produce GraphQL query string for the same data the original SQL query asked for


import os
import sys

sys.path.append(os.path.dirname(__file__))

from schema_loader import SchemaTypeInfo
from sql_parser import ParsedQuery


def _alias_to_table(parsed_query: ParsedQuery) -> dict[str, str]:
    return {t.alias: t.name for t in parsed_query.tables}


def _find_graphql_type_for_table(table_name: str, mappings: list[dict]) -> str | None:
    for m in mappings:
        if m["db_table"] == table_name:
            return m["graphql_type"]
    return None


def _find_nested_field(root_type: str, target_type: str, schema_types: list[SchemaTypeInfo]) -> str | None:
    # Understand the schema structure of SQL not just column mapping
    fields_by_type = {t.type_name: t.fields for t in schema_types}
    for f in fields_by_type.get(root_type, []):
        if f.type_name == target_type:
            return f.name
    return None


def _find_query_field(root_type: str, schema_types: list[SchemaTypeInfo]) -> str | None:
    # Find the entrypoint field on the Query type 
    for t in schema_types:
        if t.type_name != "Query":
            continue
        for f in t.fields:
            if f.type_name == root_type:
                return f.name
    return None


def build_graphql_query(parsed_query: ParsedQuery, confirmed_mappings: list[dict], schema_types: list[SchemaTypeInfo],) -> tuple[str, list[str], dict[str, list[str]]]:

    warnings: list[str] = []

    if parsed_query.aggregate_functions:
        warnings.append(
            f"Query uses aggregate function(s) {parsed_query.aggregate_functions}, "
            "which this API does not support server-side. These must be "
            "computed client-side after fetching the raw records."
        )
    if parsed_query.group_by_columns:
        warnings.append(
            f"Query uses GROUP BY on {parsed_query.group_by_columns}, which has "
            "no direct GraphQL equivalent here. Compute client-side instead."
        )

    if not parsed_query.tables:
        warnings.append("No tables found in parsed query -- cannot translate.")
        return "", warnings


    root_table = parsed_query.tables[0].name
    root_type = _find_graphql_type_for_table(root_table, confirmed_mappings)

    if root_type is None:
        warnings.append(f"Could not determine a GraphQL type for root table '{root_table}'.")
        return "", warnings

    query_field = _find_query_field(root_type, schema_types)
    if query_field is None:
        warnings.append(f"Could not find a Query entrypoint field returning '{root_type}'.")
        return "", warnings

    alias_to_table = _alias_to_table(parsed_query)

    # Work out the nested field name for every joined table.
    nested_field_by_table: dict[str, str] = {}
    for join in parsed_query.joins:
        left_alias, _ = join.left_table_column.split(".", 1)
        right_alias, _ = join.right_table_column.split(".", 1)
        left_table = alias_to_table.get(left_alias, left_alias)
        right_table = alias_to_table.get(right_alias, right_alias)
        joined_table = right_table if left_table == root_table else left_table

        joined_type = _find_graphql_type_for_table(joined_table, confirmed_mappings)
        if joined_type is None:
            warnings.append(f"Could not determine a GraphQL type for joined table '{joined_table}'.")
            continue

        nested_field = _find_nested_field(root_type, joined_type, schema_types)
        if nested_field is None:
            warnings.append(
                f"Could not find a field on '{root_type}' linking to '{joined_type}' "
                f"for the join on {join.left_table_column} = {join.right_table_column}."
            )
            continue

        nested_field_by_table[joined_table] = nested_field

    # Group confirmed mappings by which table (and therefore which level of nesting) they belong to.
    root_fields: list[str] = []
    nested_fields_by_table: dict[str, list[str]] = {}
    field_access_paths: dict[str, list[str]] = {}
    for m in confirmed_mappings:
        key = f"{m['db_table']}.{m['db_column']}"
        if m["db_table"] == root_table:
            if m["graphql_field"] not in root_fields:
                root_fields.append(m["graphql_field"])
            field_access_paths[key] = [m["graphql_field"]]
        elif m["db_table"] in nested_field_by_table:
            bucket = nested_fields_by_table.setdefault(m["db_table"], [])
            if m["graphql_field"] not in bucket:
                bucket.append(m["graphql_field"])
            field_access_paths[key] = [nested_field_by_table[m["db_table"]], m["graphql_field"]]
        else:
            warnings.append(
                f"Mapping for '{m['db_table']}.{m['db_column']}' doesn't belong to "
                "the root table or a known joined table -- omitted from the query."
            )

    # Translate the WHERE filter into a GraphQL filter argument
    filter_arg = ""
    for f in parsed_query.filters:
        filter_alias, filter_column = f.table_column.split(".", 1)
        filter_table = alias_to_table.get(filter_alias, filter_alias)

        matching_mapping = next(
            (
                m
                for m in confirmed_mappings
                if m["db_table"] == filter_table and m["db_column"] == filter_column
            ),
            None,
        )
        if matching_mapping is None:
            warnings.append(
                f"Could not map filter column '{f.table_column}' to a GraphQL field "
                "-- filter was NOT included in the generated query. Add it manually."
            )
            continue

        filter_arg = f'(filter: {{ {matching_mapping["graphql_field"]}: "{f.value}" }})'

    lines = [f"query Migrated{root_type}Query {{", f"  {query_field}{filter_arg} {{"]
    for field_name in root_fields:
        lines.append(f"    {field_name}")
    for table_name, nested_field in nested_field_by_table.items():
        lines.append(f"    {nested_field} {{")
        for field_name in nested_fields_by_table.get(table_name, []):
            lines.append(f"      {field_name}")
        lines.append("    }")
    lines.append("  }")
    lines.append("}")

    return "\n".join(lines), warnings, field_access_paths, root_type, query_field


if __name__ == "__main__":
    from sql_parser import FilterCondition, JoinCondition, TableRef

    fixture_parsed_query = ParsedQuery(
        tables=[TableRef(name="loans", alias="l"), TableRef(name="borrowers", alias="b")],
        joins=[
            JoinCondition(
                join_type="INNER",
                left_table_column="l.borrower_id",
                right_table_column="b.id",
            )
        ],
        filters=[FilterCondition(table_column="l.status", operator="=", value="active")],
    )

    fixture_confirmed_mappings = [
        {"db_table": "loans", "db_column": "loan_id", "graphql_type": "Loan", "graphql_field": "loanId", "confidence": 0.95, "method": "normalized"},
        {"db_table": "loans", "db_column": "orig_upb", "graphql_type": "Loan", "graphql_field": "originalUnpaidPrincipalBalance", "confidence": 1.0, "method": "human_confirmed"},
        {"db_table": "loans", "db_column": "status", "graphql_type": "Loan", "graphql_field": "loanStatus", "confidence": 1.0, "method": "human_confirmed"},
        {"db_table": "borrowers", "db_column": "first_name", "graphql_type": "Borrower", "graphql_field": "firstName", "confidence": 0.95, "method": "normalized"},
        {"db_table": "borrowers", "db_column": "last_name", "graphql_type": "Borrower", "graphql_field": "lastName", "confidence": 0.95, "method": "normalized"},
        {"db_table": "borrowers", "db_column": "ssn", "graphql_type": "Borrower", "graphql_field": "ssn", "confidence": 1.0, "method": "exact"},
    ]

    from schema_loader import SchemaField

    fixture_schema_types = [
        SchemaTypeInfo(
            type_name="Loan",
            fields=[
                SchemaField(name="loanId", type_name="ID", is_required=True),
                SchemaField(name="originalUnpaidPrincipalBalance", type_name="Float", is_required=True),
                SchemaField(name="loanStatus", type_name="String", is_required=True),
                SchemaField(name="borrower", type_name="Borrower", is_required=True),
            ],
        ),
        SchemaTypeInfo(
            type_name="Borrower",
            fields=[
                SchemaField(name="id", type_name="ID", is_required=True),
                SchemaField(name="firstName", type_name="String", is_required=True),
                SchemaField(name="lastName", type_name="String", is_required=True),
                SchemaField(name="ssn", type_name="String", is_required=True),
            ],
        ),
        SchemaTypeInfo(
            type_name="Query",
            fields=[SchemaField(name="loans", type_name="Loan", is_list=True, is_required=True)],
        ),
    ]

    query_string, warnings, field_access_paths, root_type, query_field = build_graphql_query(
        fixture_parsed_query, fixture_confirmed_mappings, fixture_schema_types
    )

    print("=== Generated GraphQL query ===\n")
    print(query_string)

    print("\n=== Warnings ===")
    print(warnings if warnings else "None")

    print("\n=== Field Access Paths ===")
    for key, paths in field_access_paths.items():
        print(f"{key}: {' -> '.join(paths)}")

    print(f"\n==== root_type: {root_type}, query_field: {query_field} =====")