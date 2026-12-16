# Orchestrate the migration pipeline as a state graph, with nodes for each phase of the process
# Interrupt process for human review of low-confidence mappings, and resume after confirmation/correction

import os
import sys
from dataclasses import asdict
from typing import TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

sys.path.append(os.path.dirname(__file__))

from find_queries import discover_sql_queries
from field_mapper import CONFIDENCE_THRESHOLD, build_field_mappings
from code_generator import apply_migration, generate_migrated_function_code, generate_supporting_declarations
from code_checker import run_lint, run_pytest, run_equivalence_check, generate_equivalence_test_code
from query_translator import build_graphql_query
from schema_loader import SchemaField, SchemaTypeInfo, extract_object_types, load_graphql_schema
from sql_parser import ColumnRef, FilterCondition, JoinCondition, ParsedQuery, TableRef, parse_sql_query

MAX_RETRIES = 3  # Maximum number of times FOR transient failures like subprocess timeouts
MAX_ESCALATION_ATTEMPTS  = 2

class MigrationState(TypedDict):
    file_path: str
    line_number: int
    end_line_number: int
    variable_name: str | None
    function_name: str | None
    function_start_line: int | None
    function_end_line: int | None
    original_sql: str
    mappings: list[dict]
    unresolved_mappings: list[dict]
    parsed_query: dict
    schema_types: list[dict]
    graphql_query: str
    translation_warnings: list[str]
    field_access_paths: dict[str, list[str]]
    root_type: str
    query_field: str
    new_code: str
    backup_path: str
    lint_result: dict
    equivalence_result: dict
    test_file_path: str
    test_result: dict
    retry_count: int
    escalation_attempts: int
    escalation_message: str

def _rebuild_parsed_query(d:dict) -> ParsedQuery:
    # Rebuild a ParsedQuery object from a dict representation stored in graph state
    return ParsedQuery(
        tables=[TableRef(**t) for t in d["tables"]],
        columns=[ColumnRef(**c) for c in d["columns"]],
        joins=[JoinCondition(**j) for j in d["joins"]],
        filters=[FilterCondition(**f) for f in d["filters"]],
        group_by_columns=d["group_by_columns"],
        aggregate_functions=d["aggregate_functions"],
    )

def _rebuild_schema_types(dicts:list[dict]) -> list[SchemaTypeInfo]:
    # Rebuild a list of SchemaTypeInfo objects from a dict representation stored in graph state
    return [
        SchemaTypeInfo(
            type_name=t["type_name"],
            fields=[SchemaField(**f) for f in t["fields"]],
        )
        for t in dicts
    ]


def analyze_query_node(state: MigrationState) -> MigrationState:
    # Run the first four phases of the pipeline: discover, parse, load schema, and map fields

    legacy_app_dir = os.path.join(os.path.dirname(__file__), "..", "legacy_app")
    schema_path = os.path.join(
        os.path.dirname(__file__), "..", "api_contract", "schema.graphql"
    )

    discovered_queries = discover_sql_queries(legacy_app_dir)
    discovered = discovered_queries[0]

    schema = load_graphql_schema(schema_path)
    schema_types = extract_object_types(schema)

    parsed = parse_sql_query(discovered.query_text)
    mappings = build_field_mappings(parsed, schema_types)

    confirmed = [asdict(m) for m in mappings if m.confidence >= CONFIDENCE_THRESHOLD]
    unresolved = [asdict(m) for m in mappings if m.confidence < CONFIDENCE_THRESHOLD]

    return {
        "file_path": discovered.file_path,
        "line_number": discovered.line_number,
        "end_line_number": discovered.end_line_number,
        "variable_name": discovered.variable_name,
        "function_name": discovered.enclosing_function_name or "migrated_function",
        "function_start_line": discovered.function_start_line,
        "function_end_line": discovered.function_end_line,
        "original_sql": discovered.query_text,
        "mappings": confirmed,
        "unresolved_mappings": unresolved,
        "parsed_query": asdict(parsed),
        "schema_types": [asdict(t) for t in schema_types],
        "retry_count": 0,
        "escalation_attempts": 0,
    }


def human_review_node(state: MigrationState) -> Command:
    # Halt the graph and hand off to a human for review of low-confidence mappings

    if not state["unresolved_mappings"]:
        return Command(goto="translate_query")

    human_decision = interrupt(
        {
            "reason": (
                f"These field mappings scored below the confidence threshold ({CONFIDENCE_THRESHOLD}) and need confirmation before being used."
            ),
            "unresolved_mappings": state["unresolved_mappings"],
        }
    )
    # Pass to Command(resume=...) a list of confirmed/corrected mapping dicts
    merged_mappings = state["mappings"] + human_decision

    return Command(
        update={"mappings": merged_mappings, "unresolved_mappings": []},
        goto="translate_query",
    )

def translate_query_node(state: MigrationState) -> MigrationState:
    # Translate the SQL query into a GraphQL query using the confirmed mappings

    parsed = _rebuild_parsed_query(state["parsed_query"])
    schema_types = _rebuild_schema_types(state["schema_types"])

    query_string, warnings, field_access_paths, root_type, query_field = build_graphql_query(parsed, state["mappings"], schema_types)

    return {
        "graphql_query": query_string, 
        "translation_warnings": warnings, 
        "field_access_paths": field_access_paths, 
        "root_type": root_type, 
        "query_field": query_field,
    }

def edit_code_node(state: MigrationState) -> MigrationState:
    # Generate the new code for the legacy file, replacing the SQL query with a GraphQL query
    graphql_declarations = generate_supporting_declarations(state["graphql_query"], state["original_sql"])

    new_code = generate_migrated_function_code(
        function_name=state["function_name"],
        confirmed_mappings=state["mappings"],
        field_access_paths=state["field_access_paths"],
        parsed_query_filters=state["parsed_query"]["filters"],
        schema_types=state["schema_types"],
        root_type=state["root_type"],
        query_field=state["query_field"],
    )

    backup_path = apply_migration(
        state["file_path"], 
        sql_start_line=state["line_number"],
        sql_end_line=state["end_line_number"],
        function_start_line=state["function_start_line"],
        function_end_line=state["function_end_line"],
        graphql_declarations=graphql_declarations,
        new_code=new_code,
    )

    return {"new_code": new_code, "backup_path": backup_path}

def verify_migration_node(state: MigrationState) -> MigrationState:
    # Run linting, equivalence check, and pytest on the migrated code

    lint_result = run_lint(state["file_path"])
    equivalence_result = run_equivalence_check(state["file_path"], state["backup_path"], state["function_name"])

    test_dir = os.path.dirname(state["file_path"])
    test_file_path = os.path.join(test_dir, f"test_{state['function_name']}_migration.py")
    test_code = generate_equivalence_test_code(state["function_name"], os.path.basename(state["file_path"]), os.path.basename(state["backup_path"]))

    with open(test_file_path, "w") as f:
        f.write(test_code)

    test_result = run_pytest(test_dir)

    return {
        "lint_result": lint_result,
        "equivalence_result": equivalence_result,
        "test_file_path": test_file_path,
        "test_result": test_result,
    }

def _all_checks_passed(state: MigrationState) -> bool:
    # Lint is reported but purely informational -- it does not gate pass/fail
    return (
        state["equivalence_result"]["passed"]
        and state["test_result"]["passed"]
    )

def _is_transient_failure(state: MigrationState) -> bool:
    # Determine if failure is transient issue (e.g., subprocess timeout) that can be retried
    for result in [state["equivalence_result"], state["test_result"]]:
        if not result["passed"] and "timeout" in result["output"].lower():
            return True
    return False

def decide_after_verification(state: MigrationState) -> str:
    # Decide whether to end the graph, retry, or escalate after verification step
    if _all_checks_passed(state):
        return "done"
    if _is_transient_failure(state) and state["retry_count"] < MAX_RETRIES:
        return "retry" 
    if state["escalation_attempts"] < MAX_ESCALATION_ATTEMPTS:
        return "diagnose"
    return "give_up"

def bump_retry_node(state: MigrationState) -> MigrationState:
    # Increment the retry count and prepare for a retry of the verification step
    return {"retry_count": state["retry_count"] + 1}

def diagnose_with_human_node(state: MigrationState) -> Command:
    # Halt the graph and hand off to a human for diagnosis of persistent failures
    corrected_mappings = interrupt(
        {
            "reason": "Migration verification failed. Review the failure details and current mappings below, then correct whichever one is wrong.",
            "lint_result": state["lint_result"],
            "equivalence_result": state["equivalence_result"],
            "test_result": state["test_result"],
            "current_mappings": state["mappings"],
            "attempt": state["escalation_attempts"] + 1,
            "max_attempts": MAX_ESCALATION_ATTEMPTS,
        }
    )

    return Command(
        update={
            "mappings": corrected_mappings,
            "escalation_attempts": state["escalation_attempts"] + 1,
        },
        goto="translate_query",
    )

def escalate_node(state: MigrationState) -> MigrationState:
    # Prepare an escalation message for human intervention after repeated failures
    reasons = []
    if not state["lint_result"]["passed"]:
       reasons.append(f"LINT FAILED:\n{state['lint_result']['output']}")
    if not state["equivalence_result"]["passed"]:
        reasons.append(f"EQUIVALENCE CHECK FAILED:\n{state['equivalence_result']['output']}")
    if not state["test_result"]["passed"]:
        reasons.append(f"PYTEST FAILED:\n{state['test_result']['output']}")

    message = "Migration verification failed and was NOT retried automatically. Please inspect the mapping, generated code and generator\n\n" + "\n\n".join(reasons)

    return {"escalation_message": message}

def build_graph():
    graph = StateGraph(MigrationState)
    graph.add_node("analyze_query", analyze_query_node)
    graph.add_node("human_review", human_review_node)
    graph.add_node("translate_query", translate_query_node)
    graph.add_node("edit_code", edit_code_node)
    graph.add_node("verify_migration", verify_migration_node)
    graph.add_node("bump_retry", bump_retry_node)
    graph.add_node("diagnose_with_human", diagnose_with_human_node)
    graph.add_node("escalate", escalate_node)

    graph.add_edge(START, "analyze_query")
    graph.add_edge("analyze_query", "human_review")
    graph.add_edge("translate_query", "edit_code")
    graph.add_edge("edit_code", "verify_migration")

    graph.add_conditional_edges(
        "verify_migration", 
        decide_after_verification,
        {
            "done": END,
            "retry": "bump_retry",
            "diagnose": "diagnose_with_human",
            "give_up": "escalate",
        },
    )
    graph.add_edge("bump_retry", "verify_migration")
    graph.add_edge("escalate", END)

    checkpointer = MemorySaver()
    return graph.compile(checkpointer=checkpointer)

def _handle_mapping_review(interrupt_payload: dict) -> list[dict]:
    # Returns the list of confirmed mapping dicts to resume the graph with
    print("GRAPH PAUSED.")
    print("Reason:", interrupt_payload["reason"])
    print("\nMappings needing review:")
    for m in interrupt_payload["unresolved_mappings"]:
        print(
            f"  {m['db_table']}.{m['db_column']}  ->  "
            f"{m['graphql_type']}.{m['graphql_field']}  "
            f"(confidence: {m['confidence']}, method: {m['method']})"
        )
 
    print("\n--- Your review needed ---\n")
 
    # Load the schema again here only to display valid field options
    schema_path = os.path.join(
        os.path.dirname(__file__), "..", "api_contract", "schema.graphql"
    )
    schema_types = extract_object_types(load_graphql_schema(schema_path))
    fields_by_type = {t.type_name: [f.name for f in t.fields] for t in schema_types}
 
    human_corrections = []
    for m in interrupt_payload["unresolved_mappings"]:
        available = fields_by_type.get(m["graphql_type"], [])
 
        print(f"DB column:      {m['db_table']}.{m['db_column']}")
        print(
            f"Agent's guess:  {m['graphql_type']}.{m['graphql_field']}  "
            f"(confidence: {m['confidence']}, method: {m['method']})"
        )
        print(f"Valid fields on {m['graphql_type']}: {', '.join(available)}")
 
        answer = input(
            f"Press Enter to accept '{m['graphql_field']}', "
            f"or type the correct field name: "
        ).strip()
 
        while answer and answer not in available:
            answer = input(
                f"  '{answer}' isn't a field on {m['graphql_type']}. "
                f"Choose from: {', '.join(available)} (or press Enter to accept the guess): "
            ).strip()
 
        confirmed = dict(m)
        confirmed["confidence"] = 1.0
        if answer:
            confirmed["graphql_field"] = answer
            confirmed["method"] = "human_corrected"
        else:
            confirmed["method"] = "human_confirmed"
        human_corrections.append(confirmed)
        print()
 
    return human_corrections
 
 
def _handle_diagnosis_review(interrupt_payload: dict) -> list[dict]:
    # Loop for verification failures
    print("\n=== VERIFICATION FAILED -- human diagnosis needed ===")
    print(f"(attempt {interrupt_payload['attempt']} of {interrupt_payload['max_attempts']})\n")
    print(interrupt_payload["reason"])
 
    if not interrupt_payload["lint_result"]["passed"]:
        print("\n--- Lint output ---")
        print(interrupt_payload["lint_result"]["output"])
    if not interrupt_payload["equivalence_result"]["passed"]:
        print("\n--- Equivalence check output ---")
        print(interrupt_payload["equivalence_result"]["output"])
    # if not interrupt_payload["test_result"]["passed"]:
    #     print("\n--- Pytest output ---")
    #     print(interrupt_payload["test_result"]["output"])

    schema_path = os.path.join(os.path.dirname(__file__), "..", "api_contract", "schema.graphql")
    schema_types = extract_object_types(load_graphql_schema(schema_path))
    fields_by_type = {t.type_name: [f.name for f in t.fields] for t in schema_types}
    
    mappings = [dict(m) for m in interrupt_payload["current_mappings"]]
 
    print("\nCurrent mappings:")
    for i, m in enumerate(mappings):
        print(
            f"  [{i}] {m['db_table']}.{m['db_column']}  ->  "
            f"{m['graphql_type']}.{m['graphql_field']}  (method: {m['method']})"
        )
 
    print("\nEnter the index of a mapping to fix, or press Enter when done (pressing Enter immediately just retries verification unchanged):")
    while True:
        choice = input("Index to fix (or Enter to finish): ").strip()
        if not choice:
            break
        try:
            idx = int(choice)
            target = mappings[idx]
        except (ValueError, IndexError):
            print("Invalid index -- try again.")
            continue

        available = fields_by_type.get(target["graphql_type"], [])
        new_field = input(
            f"Correct GraphQL field for {target['db_table']}.{target['db_column']} "
            f"(currently '{target['graphql_field']}'). Valid fields on {target['graphql_type']}: {','.join(available)}: "
        ).strip()

        while new_field and new_field not in available:
            new_field = input(f" '{new_field}' isn't a fiels on {target['graphql_type']}. Choose from {','.join(available)} (or press Enter to leave unchanged): "
        ).strip()

        if new_field:
            target["graphql_field"] = new_field
            target["method"] = "human_corrected"
            target["confidence"] = 1.0
 
    return mappings
 
 
if __name__ == "__main__":
    app = build_graph()
    config = {"configurable": {"thread_id": "demo-migration-1"}}
 
    print("=== Running graph: Phases 1-4, then the human review gate ===\n")
    result = app.invoke({}, config=config)
 
    # Pause graph multiple times
    while "__interrupt__" in result:
        interrupt_payload = result["__interrupt__"][0].value
 
        if "unresolved_mappings" in interrupt_payload:
            resume_value = _handle_mapping_review(interrupt_payload)
        elif "current_mappings" in interrupt_payload:
            resume_value = _handle_diagnosis_review(interrupt_payload)
        else:
            print("Unrecognized interrupt payload -- stopping.")
            print(interrupt_payload)
            break
 
        result = app.invoke(Command(resume=resume_value), config=config)
 
    print("\n=== Final mappings ===")
    for m in result["mappings"]:
        print(
            f"  {m['db_table']}.{m['db_column']}  ->  "
            f"{m['graphql_type']}.{m['graphql_field']}  "
            f"(confidence: {m['confidence']}, method: {m['method']})"
        )
 
    print("\n=== Generated GraphQL query ===\n")
    print(result["graphql_query"])
    print("\n=== Translation warnings ===")
    print(result["translation_warnings"] or "None")
 
    print("\n=== File updated ===")
    print(f"Edited: {result['file_path']}")
    print(f"Backup saved to: {result['backup_path']}")
 
    print("\n=== Lint ===")
    print(f"Passed: {result['lint_result']['passed']}")
    if not result["lint_result"]["passed"]:
        print(result["lint_result"]["output"])
 
    print("\n=== Equivalence check (migrated vs. original output) ===")
    print(f"Passed: {result['equivalence_result']['passed']}")
    print(result["equivalence_result"]["output"])
 
    # print(f"\n=== Generated regression test: {result['test_file_path']} ===")
    # print(f"pytest passed: {result['test_result']['passed']}")
    # if not result["test_result"]["passed"]:
    #     print(result["test_result"]["output"])
 
    print(f"\n=== Retry count: {result.get('retry_count', 0)} ===")
 
    escalation_message = result.get("escalation_message")
    if escalation_message:
        print("\n=== ESCALATED TO HUMAN ===")
        print(escalation_message)
    else:
        print("\n=== Migration verified successfully -- no escalation needed ===")
 