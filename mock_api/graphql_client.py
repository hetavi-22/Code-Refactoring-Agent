# Reads data from same sqlite database but returns according to API contract

import os
import sqlite3

DB_PATH = os.path.join(
    os.path.dirname(__file__), "..", "legacy_app", "mortgage.db"
)


def execute(query: str, variables: dict | None = None) -> dict:
    # Made just for the mock sql query we are using
    
    variables = variables or {}
    status_filter = variables.get("status", "active")

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(
        """
        SELECT l.loan_id, l.orig_upb, l.status,
               b.id as borrower_id, b.first_name, b.last_name, b.ssn
        FROM loans l
        JOIN borrowers b ON l.borrower_id = b.id
        WHERE l.status = ?
        """,
        (status_filter,),
    )
    rows = cur.fetchall()
    conn.close()

    loans = [
        {
            "loanId": str(row["loan_id"]),
            "originalUnpaidPrincipalBalance": row["orig_upb"],
            "loanStatus": row["status"],
            "borrower": {
                "id": str(row["borrower_id"]),
                "firstName": row["first_name"],
                "lastName": row["last_name"],
                "ssn": row["ssn"],
            },
        }
        for row in rows
    ]
    return {"data": {"loans": loans}}


if __name__ == "__main__":
    result = execute(
        query="query ActiveLoans { loans(filter: { loanStatus: \"active\" }) { ... } }",
        variables={"status": "active"},
    )
    for loan in result["data"]["loans"]:
        print(loan)