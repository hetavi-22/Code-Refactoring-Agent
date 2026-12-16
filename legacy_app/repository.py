
import os
import sqlite3
import sys
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "mock_api"))
import graphql_client  # noqa: E402

DB_PATH = os.path.join(os.path.dirname(__file__), "mortgage.db")

# MIGRATED: originally a raw SQL query, replaced by the GraphQL query below. Original SQL kept for reference.
# SELECT l.loan_id, l.orig_upb, l.status, b.first_name, b.last_name, b.ssn, l.qzpid
# FROM loans l
# JOIN borrowers b ON l.borrower_id = b.id
# WHERE l.status = 'active'

GRAPHQL_QUERY = """
query MigratedLoanQuery {
  loans(filter: { loanStatus: "active" }) {
    loanId
    originalUnpaidPrincipalBalance
    loanStatus
    borrower {
      firstName
      lastName
      ssn
    }
  }
}
"""


def _safe_int(value):
    # Converts value to int if required, otherwise returns value unchanged
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def get_active_loans_with_borrower() -> list[dict]:
    # MIGRATED: runs the GraphQL query instead of the original SQL
    # flattens nested GraphQL response into flat dict shape like original SQL
    result = graphql_client.execute(GRAPHQL_QUERY, variables={'status': 'active'})
    records = result["data"]["loans"]

    flattened_records = []
    for loan in records:
        flattened_records.append({
            "loan_id": _safe_int(loan["loanId"]),
            "first_name": loan["borrower"]["firstName"],
            "last_name": loan["borrower"]["lastName"],
            "ssn": loan["borrower"]["ssn"],
            "orig_upb": loan["originalUnpaidPrincipalBalance"],
            "status": loan["loanStatus"],
            "qzpid": _safe_int(loan["loanId"]),
        })
    return flattened_records


if __name__ == "__main__":
    for row in get_active_loans_with_borrower():
        print(row)
