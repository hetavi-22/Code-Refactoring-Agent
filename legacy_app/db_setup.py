"""
Builds a mock mortgage database on SQLite.
repository.py queries it directly with SQL.
graphql_client.py reads from it, but reshapes the data the way the API contract (schema.graphql) describes.
"""

import os
import sqlite3

DB_PATH = os.path.join(os.path.dirname(__file__), "mortgage.db")


def build_db() -> None:
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE borrowers (
            id INTEGER PRIMARY KEY,
            first_name TEXT,
            last_name TEXT,
            ssn TEXT
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE loans (
            loan_id INTEGER PRIMARY KEY,
            borrower_id INTEGER,
            orig_upb REAL,
            status TEXT,
            FOREIGN KEY (borrower_id) REFERENCES borrowers(id)
        )
        """
    )

    cur.executemany(
        "INSERT INTO borrowers (id, first_name, last_name, ssn) VALUES (?, ?, ?, ?)",
        [
            (1, "Jane", "Doe", "111-11-1111"),      # fake SSN, demo only
            (2, "Sam", "Rivera", "222-22-2222"),
            (3, "Alex", "Chen", "333-33-3333"),
        ],
    )
    cur.executemany(
        "INSERT INTO loans (loan_id, borrower_id, orig_upb, status) VALUES (?, ?, ?, ?)",
        [
            (1001, 1, 250000.00, "active"),
            (1002, 2, 180000.00, "paid_off"),
            (1003, 3, 320000.00, "active"),
        ],
    )

    conn.commit()
    conn.close()
    print(f"Mock mortgage DB built at: {DB_PATH}")


if __name__ == "__main__":
    build_db()