# Code Refactoring Agent

An AI agent that migrates legacy data-access code from direct SQL queries to a GraphQL API.

The agent scans a legacy Python repository, finds the SQL queries it runs, maps the database columns to the fields in a GraphQL schema, rewrites each query as a GraphQL call, generates the refactored code, and checks the result against tests.

## How it works

The agent runs as a pipeline of steps, wired together in `agent/graph.py`:

1. **Find queries** (`find_queries.py`): locates the SQL statements in the legacy code.
2. **Parse SQL** (`sql_parser.py`): breaks each query into its tables, columns, joins and filters.
3. **Load schema** (`schema_loader.py`): reads the target GraphQL API contract.
4. **Map fields** (`field_mapper.py`): matches database columns to GraphQL types and fields.
5. **Translate query** (`query_translator.py`): turns each SQL query into an equivalent GraphQL query.
6. **Generate code** (`code_generator.py`): rewrites the legacy functions to call the GraphQL API.
7. **Check code** (`code_checker.py`): validates the generated code and runs the migration tests.

## Project structure

```
.
├── agent/                 # The refactoring agent
│   ├── graph.py           # Pipeline that connects the steps
│   ├── find_queries.py
│   ├── sql_parser.py
│   ├── schema_loader.py
│   ├── field_mapper.py
│   ├── query_translator.py
│   ├── code_generator.py
│   └── code_checker.py
├── api_contract/
│   └── schema.graphql     # Target GraphQL schema
├── legacy_app/            # Sample legacy app to migrate
│   ├── db_setup.py        # Creates and seeds the SQLite database
│   ├── repository.py      # Legacy data-access layer (SQL)
│   └── test_get_active_loans_with_borrower_migration.py
└── mock_api/
    └── graphql_client.py  # Mock GraphQL client used for testing
```

## Example

The sample legacy app is a mortgage loan repository backed by SQLite. The included test covers migrating `get_active_loans_with_borrower`, a query that joins active loans with their borrower details, from SQL to the GraphQL API. It checks that the migrated function returns the same results as the original.

## Getting started

### Setup

```bash
git clone https://github.com/hetavi-22/Code-Refactoring-Agent.git
cd Code-Refactoring-Agent
python -m venv .venv
source .venv/bin/activate
```

Create the sample database:

```bash
python legacy_app/db_setup.py
```

### Run the agent

```bash
python agent/graph.py
```

### Run the tests

```bash
pytest legacy_app/
```
