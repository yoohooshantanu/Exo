"""
scripts/cleanup_duplicate_star_parameters.py

Production Database Duplicate Star Parameters Cleanup Utility.
Provides a safe, reviewed, deterministic cleanup for duplicate `is_default=True` rows
in `star_parameters` caused by multi-planet system ingestion in legacy pipeline runs.

Selection Rules (Deterministic Tie-Breaking):
For each (star_id, param_name) with multiple is_default=True rows:
1. Priority 1: Latest ingestion run (valid_from timestamp).
2. Priority 2: Stable deterministic UUID sorting (param_id ASC).

Rows not selected are set to is_default = False (preserving data lineage).
Value and uncertainties are strictly kept together from the exact same selected row.
No rows are selected by 'highest precision' or error cherry-picking.

Usage:
  Dry run (default, safe, read-only):
    python scripts/cleanup_duplicate_star_parameters.py

  Execute cleanup (requires explicit flag):
    python scripts/cleanup_duplicate_star_parameters.py --execute
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from sqlalchemy import text
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
load_dotenv(PROJECT_ROOT / ".env")

from modules.db_sync import create_sync_engine
from sqlalchemy.orm import sessionmaker


def find_and_clean_duplicates(execute: bool = False, session=None) -> dict:
    close_session = False
    if session is None:
        engine = create_sync_engine()
        Session = sessionmaker(bind=engine)
        session = Session()
        close_session = True

    try:
        # 1. Find all (star_id, param_name) pairs with multiple is_default=True records
        duplicate_groups = session.execute(text("""
            SELECT star_id, param_name, COUNT(*) as count
            FROM star_parameters
            WHERE is_default = true AND valid_to IS NULL
            GROUP BY star_id, param_name
            HAVING COUNT(*) > 1
            ORDER BY count DESC;
        """)).fetchall()

        total_duplicate_groups = len(duplicate_groups)
        total_redundant_rows = sum(r[2] - 1 for r in duplicate_groups)

        print("=" * 70)
        print("EXO STAR PARAMETERS DEDUPLICATION AUDIT")
        print("=" * 70)
        print(f"Mode: {'EXECUTE (CHANGES COMMITTED)' if execute else 'DRY RUN (READ-ONLY)'}")
        print(f"Distinct (star_id, param_name) groups with duplicates: {total_duplicate_groups}")
        print(f"Total redundant is_default=True rows to de-activate   : {total_redundant_rows}")
        print("-" * 70)

        if total_duplicate_groups == 0:
            print("No duplicate default star_parameters rows found. Database is clean.")
            return {
                "duplicate_groups": 0,
                "redundant_rows": 0,
                "updated_rows": 0,
            }

        # 2. For each group, rank rows deterministically
        # Partition by (star_id, param_name), order by valid_from DESC, uncertainties DESC, param_id ASC
        ranked_query = text("""
            WITH ranked AS (
                SELECT
                    param_id,
                    star_id,
                    param_name,
                    value,
                    uncertainty_upper,
                    uncertainty_lower,
                    ROW_NUMBER() OVER (
                        PARTITION BY star_id, param_name
                        ORDER BY
                            valid_from DESC NULLS LAST,
                            param_id ASC
                    ) AS rnk
                FROM star_parameters
                WHERE is_default = true AND valid_to IS NULL
            )
            SELECT param_id, star_id, param_name, value, uncertainty_upper, uncertainty_lower, rnk
            FROM ranked
            WHERE rnk > 1;
        """)

        to_deactivate = session.execute(ranked_query).fetchall()
        deactivate_ids = [str(r[0]) for r in to_deactivate]

        print(f"Identified {len(deactivate_ids)} redundant rows to mark is_default=false.")
        if len(deactivate_ids) > 0:
            print("Sample redundant rows (first 5):")
            for r in to_deactivate[:5]:
                print(f"  param_id={r[0]} star_id={r[1]} {r[2]}={r[3]} (rank={r[6]})")

        if execute:
            chunk_size = 1000
            updated_count = 0
            for i in range(0, len(deactivate_ids), chunk_size):
                chunk = tuple(deactivate_ids[i:i + chunk_size])
                res = session.execute(
                    text("""
                        UPDATE star_parameters
                        SET is_default = false
                        WHERE param_id IN :pids
                    """),
                    {"pids": chunk}
                )
                updated_count += res.rowcount
            session.commit()
            print("-" * 70)
            print(f"SUCCESS: De-activated {updated_count} duplicate star_parameters rows.")
            return {
                "duplicate_groups": total_duplicate_groups,
                "redundant_rows": total_redundant_rows,
                "updated_rows": updated_count,
            }
        else:
            print("-" * 70)
            print("DRY RUN COMPLETE: No database modifications made. Run with --execute to apply.")
            return {
                "duplicate_groups": total_duplicate_groups,
                "redundant_rows": total_redundant_rows,
                "updated_rows": 0,
            }
    finally:
        if close_session:
            session.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Clean duplicate default star_parameters rows.")
    parser.add_argument("--execute", action="store_true", help="Apply cleanup modifications (default is dry-run).")
    args = parser.parse_args()
    find_and_clean_duplicates(execute=args.execute)
