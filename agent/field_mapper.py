#bMap GraphQL type and field correspond to each correspond DB table and column with confidence score

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from sql_parser import ParsedQuery
from schema_loader import SchemaField, SchemaTypeInfo

CONFIDENCE_THRESHOLD = 0.85


@dataclass
class FieldMapping:
    db_table: str
    db_column: str
    graphql_type: str
    graphql_field: str
    confidence: float
    method: str


def _normalize(name: str) -> str:
    # Strips whitespace and lowercases
    return re.sub(r"[_\s]", "", name).lower()


def _singular(word: str) -> str:
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def map_table_to_type(table_name: str, schema_types: list[SchemaTypeInfo]) -> tuple[str | None, float]:

    candidate = _singular(table_name).capitalize()

    best_name: str | None = None
    best_score = 0.0

    for t in schema_types:
        if t.type_name == "Query":
            continue  # Query is the API entrypoint, not a data type to map onto

        if t.type_name == candidate:
            return t.type_name, 1.0

        score = SequenceMatcher(None, _normalize(t.type_name), _normalize(candidate)).ratio()
        if score > best_score:
            best_score = score
            best_name = t.type_name

    return best_name, best_score


def map_column_to_field(column_name: str, type_fields: list[SchemaField]) -> tuple[str | None, float, str]:

    # Strategy 1: exact match once normalized
    for f in type_fields:
        if f.name == column_name:
            return f.name, 1.0, "exact"

    # Strategy 2: normalized match (ignores case, whitespace, underscores)
    normalized_column = _normalize(column_name)
    for f in type_fields:
        if _normalize(f.name) == normalized_column:
            return f.name, 0.95, "normalized"

    # Strategy 3: fuzzy similarity across every field on this type
    best_name: str | None = None
    best_score = 0.0
    for f in type_fields:
        score = SequenceMatcher(None, normalized_column, _normalize(f.name)).ratio()
        if score > best_score:
            best_score = score
            best_name = f.name

    return best_name, best_score, "fuzzy"


def build_field_mappings(parsed_query: ParsedQuery, schema_types: list[SchemaTypeInfo]) -> list[FieldMapping]:
    # Produces one FieldMapping per column in the parsed query's SELECT list
    alias_to_table = {t.alias: t.name for t in parsed_query.tables}
    type_fields_by_name = {t.type_name: t.fields for t in schema_types}
    table_to_type_cache: dict[str, tuple[str | None, float]] = {}

    mappings: list[FieldMapping] = []

    for column in parsed_query.columns:
        table_name = alias_to_table.get(column.table_alias, column.table_alias)

        if table_name not in table_to_type_cache:
            table_to_type_cache[table_name] = map_table_to_type(table_name, schema_types)
        graphql_type, type_confidence = table_to_type_cache[table_name]

        if graphql_type is None:
            mappings.append(
                FieldMapping(
                    db_table=table_name,
                    db_column=column.column_name,
                    graphql_type="UNKNOWN",
                    graphql_field="UNKNOWN",
                    confidence=0.0,
                    method="no_type_match",
                )
            )
            continue

        fields_for_type = type_fields_by_name.get(graphql_type, [])
        field_name, field_confidence, method = map_column_to_field(column.column_name, fields_for_type)

        overall_confidence = min(type_confidence, field_confidence)

        mappings.append(
            FieldMapping(
                db_table=table_name,
                db_column=column.column_name,
                graphql_type=graphql_type,
                graphql_field=field_name or "UNKNOWN",
                confidence=round(overall_confidence, 2),
                method=method,
            )
        )

    return mappings


if __name__ == "__main__":
    import os
    import sys

    sys.path.append(os.path.dirname(__file__))

    from find_queries import discover_sql_queries
    from sql_parser import parse_sql_query
    from schema_loader import extract_object_types, load_graphql_schema

    legacy_app_dir = os.path.join(os.path.dirname(__file__), "..", "legacy_app")
    schema_path = os.path.join(os.path.dirname(__file__), "..", "api_contract", "schema.graphql")

    schema = load_graphql_schema(schema_path)
    schema_types = extract_object_types(schema)

    for discovered in discover_sql_queries(legacy_app_dir):
        parsed = parse_sql_query(discovered.query_text)
        mappings = build_field_mappings(parsed, schema_types)

        print(f"--- {discovered.file_path}:{discovered.line_number} ---")
        for m in mappings:
            flag = "  <-- NEEDS HUMAN REVIEW" if m.confidence < CONFIDENCE_THRESHOLD else ""
            print(
                f"  {m.db_table}.{m.db_column}  ->  {m.graphql_type}.{m.graphql_field}  "
                f"(confidence: {m.confidence}, method: {m.method}){flag}"
            )