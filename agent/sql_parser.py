# Turn raw SQL query string into structured tables, columns, joins, filters, and any aggregation

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp


@dataclass
class TableRef:
    name: str
    alias: str 


@dataclass
class ColumnRef:
    table_alias: str
    column_name: str


@dataclass
class JoinCondition:
    join_type: str
    left_table_column: str
    right_table_column: str


@dataclass
class FilterCondition:
    table_column: str
    operator: str
    value: str


@dataclass
class ParsedQuery:
    tables: list[TableRef] = field(default_factory=list)
    columns: list[ColumnRef] = field(default_factory=list)
    joins: list[JoinCondition] = field(default_factory=list)
    filters: list[FilterCondition] = field(default_factory=list)
    aggregate_functions: list[str] = field(default_factory=list)
    group_by_columns: list[str] = field(default_factory=list)


def parse_sql_query(sql_text: str) -> ParsedQuery:
    # Parses one SQL SELECT statement into a ParsedQuery
    
    tree = sqlglot.parse_one(sql_text)

    result = ParsedQuery()

    for table_node in tree.find_all(exp.Table):
        result.tables.append(
            TableRef(name=table_node.name, alias=table_node.alias_or_name)
        )

    for select_expr in tree.expressions:
        if isinstance(select_expr, exp.Column):
            result.columns.append(
                ColumnRef(
                    table_alias=select_expr.table,
                    column_name=select_expr.name,
                )
            )

    for join_node in tree.find_all(exp.Join):
        on_condition = join_node.args.get("on")
        join_type = (join_node.args.get("kind") or "INNER").upper()

        if isinstance(on_condition, exp.EQ):
            left, right = on_condition.this, on_condition.expression
            if isinstance(left, exp.Column) and isinstance(right, exp.Column):
                result.joins.append(
                    JoinCondition(
                        join_type=join_type,
                        left_table_column=f"{left.table}.{left.name}",
                        right_table_column=f"{right.table}.{right.name}",
                    )
                )

    where_node = tree.args.get("where")
    if where_node is not None:
        condition = where_node.this
        if isinstance(condition, exp.EQ) and isinstance(condition.this, exp.Column):
            column = condition.this
            literal = condition.expression
            result.filters.append(
                FilterCondition(
                    table_column=f"{column.table}.{column.name}",
                    operator="=",
                    value=str(literal.this) if isinstance(literal, exp.Literal) else str(literal),
                )
            )

    for agg_node in tree.find_all(exp.AggFunc):
        result.aggregate_functions.append(type(agg_node).__name__.upper())

    group_node = tree.args.get("group")
    if group_node is not None:
        for group_expr in group_node.expressions:
            if isinstance(group_expr, exp.Column):
                result.group_by_columns.append(f"{group_expr.table}.{group_expr.name}")

    return result


if __name__ == "__main__":
    import os
    import sys

    sys.path.append(os.path.dirname(__file__))
    from find_queries import discover_sql_queries


    legacy_app_dir = os.path.join(os.path.dirname(__file__), "..", "legacy_app")
    discovered_queries = discover_sql_queries(legacy_app_dir)

    if not discovered_queries:
        print("No SQL queries discovered -- nothing to parse.")

    for discovered in discovered_queries:
        print(f"=== {discovered.file_path}:{discovered.line_number} "
              f"(variable: {discovered.variable_name}) ===\n")

        parsed = parse_sql_query(discovered.query_text)

        print("Tables:")
        for t in parsed.tables:
            print(f"  {t.name} (alias: {t.alias})")

        print("\nColumns selected:")
        for c in parsed.columns:
            print(f"  {c.table_alias}.{c.column_name}")

        print("\nJoins:")
        for j in parsed.joins:
            print(f"  {j.join_type} JOIN ON {j.left_table_column} = {j.right_table_column}")

        print("\nFilters:")
        for f_ in parsed.filters:
            print(f"  {f_.table_column} {f_.operator} '{f_.value}'")

        print("\nAggregate functions used:", parsed.aggregate_functions or "none")
        print("Group by columns:", parsed.group_by_columns or "none")