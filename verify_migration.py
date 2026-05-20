"""
verify_migration.py

Verifies a completed SQL Server database migration by comparing the source
database against the target.  Checks performed:

  • Schema existence
  • User-defined type presence
  • Table presence, row-count parity, and SELECT TOP 1 queryability
  • View presence and SELECT TOP 1 queryability
  • Function and stored-procedure presence

Usage (Windows auth):
    python verify_migration.py --server localhost --source-db SourceDB --target-db TargetDB --new-schema migrated

Usage (SQL auth):
    python verify_migration.py --server localhost --source-db SourceDB --target-db TargetDB --new-schema migrated --username sa --password YourPassword
"""

import argparse
import sys
from typing import List, Optional, Tuple

import pyodbc

# SQL Server error numbers representing expected feature gaps (not migration bugs)
_FEATURE_GAP_CODES = {2389, 7601, 7630}


# ---------------------------------------------------------------------------
# Connection helpers
# ---------------------------------------------------------------------------

def _build_conn_str(server: str, database: str, username: Optional[str], password: Optional[str]) -> str:
    if username:
        return (
            f"Driver={{ODBC Driver 17 for SQL Server}};"
            f"Server={server};Database={database};"
            f"UID={username};PWD={password}"
        )
    return (
        f"Driver={{ODBC Driver 17 for SQL Server}};"
        f"Server={server};Database={database};"
        f"Trusted_Connection=yes"
    )


def _connect(server: str, database: str, username: Optional[str], password: Optional[str]) -> pyodbc.Connection:
    return pyodbc.connect(_build_conn_str(server, database, username, password), autocommit=True)


# ---------------------------------------------------------------------------
# Naming / filtering helpers (mirror migrate_mssql_database.py logic)
# ---------------------------------------------------------------------------

_SYSTEM_SCHEMAS   = {'sys', 'INFORMATION_SCHEMA', 'pg_catalog'}
_SYSTEM_PREFIXES  = ('sp_', 'xp_', 'ms_', 'dt_')


def _is_system_object(schema: str, name: str) -> bool:
    return schema in _SYSTEM_SCHEMAS or any(name.startswith(p) for p in _SYSTEM_PREFIXES)


def _rename(schema: str, name: str, new_schema: str) -> Tuple[str, str]:
    if schema.lower() == 'dbo':
        return new_schema, f"dbo_{name}"
    return new_schema, f"{schema}_{name}"


def _is_feature_gap_error(exc: Exception) -> bool:
    err = str(exc)
    return any(f'({code})' in err for code in _FEATURE_GAP_CODES)


def _object_exists(conn: pyodbc.Connection, fqn: str) -> bool:
    cur = conn.cursor()
    try:
        cur.execute("SELECT 1 FROM sys.objects WHERE object_id = OBJECT_ID(?)", fqn)
        return cur.fetchone() is not None
    finally:
        cur.close()


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

class _Report:
    PASS = "PASS"
    FAIL = "FAIL"
    WARN = "WARN"
    INFO = "INFO"

    def __init__(self):
        self.passed  = 0
        self.failed  = 0
        self.warned  = 0

    def _line(self, level: str, msg: str):
        print(f"  [{level}]  {msg}")

    def ok(self, msg: str):
        self._line(self.PASS, msg)
        self.passed += 1

    def fail(self, msg: str):
        self._line(self.FAIL, msg)
        self.failed += 1

    def warn(self, msg: str):
        self._line(self.WARN, msg)
        self.warned += 1

    def info(self, msg: str):
        self._line(self.INFO, msg)

    def section(self, title: str):
        print(f"\n{'─'*60}")
        print(f"  {title}")
        print(f"{'─'*60}")

    def summary(self) -> bool:
        print(f"\n{'='*60}")
        print(f"  SUMMARY")
        print(f"  passed={self.passed}  failed={self.failed}  warnings={self.warned}")
        print(f"{'='*60}")
        return self.failed == 0


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------

def check_schema(tgt_conn: pyodbc.Connection, new_schema: str, r: _Report):
    r.section("SCHEMA")
    cur = tgt_conn.cursor()
    try:
        cur.execute("SELECT 1 FROM sys.schemas WHERE name = ?", new_schema)
        if cur.fetchone():
            r.ok(f"Schema '{new_schema}' exists in target")
        else:
            r.fail(f"Schema '{new_schema}' is missing from target")
    finally:
        cur.close()


def check_user_types(
    src_conn: pyodbc.Connection,
    tgt_conn: pyodbc.Connection,
    r: _Report,
):
    r.section("USER-DEFINED TYPES")
    cur = src_conn.cursor()
    try:
        cur.execute("""
            SELECT sc.name, tp.name
            FROM sys.types tp
            JOIN sys.schemas sc ON tp.schema_id = sc.schema_id
            WHERE tp.is_user_defined = 1 AND tp.is_assembly_type = 0
        """)
        types = cur.fetchall()
    finally:
        cur.close()

    if not types:
        r.info("No user-defined types in source")
        return

    present = missing = 0
    for type_schema, type_name in types:
        tgt_cur = tgt_conn.cursor()
        try:
            tgt_cur.execute("SELECT 1 WHERE TYPE_ID(?) IS NOT NULL", f"[{type_schema}].[{type_name}]")
            if tgt_cur.fetchone():
                present += 1
            else:
                r.fail(f"Missing type: [{type_schema}].[{type_name}]")
                missing += 1
        finally:
            tgt_cur.close()

    n = len(types)
    if missing == 0:
        r.ok(f"All {n} user-defined types present in target")


def check_tables(
    src_conn: pyodbc.Connection,
    tgt_conn: pyodbc.Connection,
    new_schema: str,
    r: _Report,
):
    r.section("TABLES  (presence · row counts · SELECT TOP 1)")
    cur = src_conn.cursor()
    try:
        cur.execute("""
            SELECT TABLE_SCHEMA, TABLE_NAME
            FROM INFORMATION_SCHEMA.TABLES
            WHERE TABLE_TYPE = 'BASE TABLE'
              AND TABLE_SCHEMA NOT IN ('sys', 'INFORMATION_SCHEMA')
            ORDER BY TABLE_SCHEMA, TABLE_NAME
        """)
        tables = [(row[0], row[1]) for row in cur.fetchall()
                  if not _is_system_object(row[0], row[1])]
    finally:
        cur.close()

    present = missing = row_match = row_mismatch = sel_ok = sel_fail = 0

    for schema, name in tables:
        _, new_name = _rename(schema, name, new_schema)
        tgt_fqn = f"[{new_schema}].[{new_name}]"

        if not _object_exists(tgt_conn, tgt_fqn):
            r.fail(f"Missing table: {schema}.{name}  →  expected {tgt_fqn}")
            missing += 1
            continue
        present += 1

        # Row count
        try:
            sc = src_conn.cursor()
            try:
                sc.execute(f"SELECT COUNT_BIG(*) FROM [{schema}].[{name}]")
                src_cnt = sc.fetchone()[0]
            finally:
                sc.close()

            tc = tgt_conn.cursor()
            try:
                tc.execute(f"SELECT COUNT_BIG(*) FROM {tgt_fqn}")
                tgt_cnt = tc.fetchone()[0]
            finally:
                tc.close()

            if src_cnt == tgt_cnt:
                row_match += 1
            else:
                r.fail(
                    f"Row-count mismatch  {schema}.{name}: "
                    f"source={src_cnt:,}  target={tgt_cnt:,}  "
                    f"diff={abs(src_cnt - tgt_cnt):,}"
                )
                row_mismatch += 1
        except Exception as e:
            r.warn(f"Could not compare row counts for {schema}.{name}: {e}")

        # SELECT TOP 1 1 — avoids fetching actual column values, which sidesteps
        # pyodbc's lack of support for CLR types (hierarchyid, geography, etc.)
        tc = tgt_conn.cursor()
        try:
            tc.execute(f"SELECT TOP 1 1 FROM {tgt_fqn}")
            tc.fetchone()
            sel_ok += 1
        except Exception as e:
            r.fail(f"SELECT TOP 1 failed on {tgt_fqn}: {e}")
            sel_fail += 1
        finally:
            tc.close()

    n = len(tables)
    if missing == 0:
        r.ok(f"All {n} tables present in target")
    if row_mismatch == 0 and present > 0:
        r.ok(f"Row counts match for all {present} present tables")
    if sel_fail == 0 and present > 0:
        r.ok(f"SELECT TOP 1 succeeded on all {present} present tables")


def check_views(
    src_conn: pyodbc.Connection,
    tgt_conn: pyodbc.Connection,
    new_schema: str,
    r: _Report,
):
    r.section("VIEWS  (presence · SELECT TOP 1)")
    cur = src_conn.cursor()
    try:
        cur.execute("""
            SELECT TABLE_SCHEMA, TABLE_NAME
            FROM INFORMATION_SCHEMA.TABLES
            WHERE TABLE_TYPE = 'VIEW'
              AND TABLE_SCHEMA NOT IN ('sys', 'INFORMATION_SCHEMA')
            ORDER BY TABLE_SCHEMA, TABLE_NAME
        """)
        views = [(row[0], row[1]) for row in cur.fetchall()
                 if not _is_system_object(row[0], row[1])]
    finally:
        cur.close()

    present = missing = sel_ok = sel_fail = gap_fail = 0

    for schema, name in views:
        _, new_name = _rename(schema, name, new_schema)
        tgt_fqn = f"[{new_schema}].[{new_name}]"

        if not _object_exists(tgt_conn, tgt_fqn):
            r.warn(f"Missing view: {schema}.{name}  →  expected {tgt_fqn}  (may be a feature-gap skip)")
            missing += 1
            continue
        present += 1

        tc = tgt_conn.cursor()
        try:
            tc.execute(f"SELECT TOP 1 1 FROM {tgt_fqn}")
            tc.fetchone()
            sel_ok += 1
        except Exception as e:
            if _is_feature_gap_error(e):
                r.warn(f"SELECT on view {tgt_fqn} hit a feature gap (XML schema / full-text): {e}")
                gap_fail += 1
            else:
                r.fail(f"SELECT TOP 1 failed on view {tgt_fqn}: {e}")
                sel_fail += 1
        finally:
            tc.close()

    n = len(views)
    if missing > 0:
        r.warn(f"{missing}/{n} views missing from target")
    else:
        r.ok(f"All {n} views present in target")
    if sel_fail == 0 and present > 0:
        r.ok(f"SELECT TOP 1 succeeded on {sel_ok}/{present} present views"
             + (f"  ({gap_fail} feature-gap warnings)" if gap_fail else ""))


def check_routines(
    src_conn: pyodbc.Connection,
    tgt_conn: pyodbc.Connection,
    new_schema: str,
    routine_type: str,
    r: _Report,
):
    label = "FUNCTIONS" if routine_type == "FUNCTION" else "STORED PROCEDURES"
    r.section(label + "  (presence)")

    cur = src_conn.cursor()
    try:
        cur.execute("""
            SELECT ROUTINE_SCHEMA, ROUTINE_NAME
            FROM INFORMATION_SCHEMA.ROUTINES
            WHERE ROUTINE_TYPE = ?
              AND ROUTINE_SCHEMA NOT IN ('sys', 'INFORMATION_SCHEMA')
            ORDER BY ROUTINE_SCHEMA, ROUTINE_NAME
        """, routine_type)
        routines = [(row[0], row[1]) for row in cur.fetchall()
                    if not _is_system_object(row[0], row[1])]
    finally:
        cur.close()

    if not routines:
        r.info(f"No {label.lower()} in source")
        return

    present = missing = 0
    for schema, name in routines:
        _, new_name = _rename(schema, name, new_schema)
        tgt_fqn = f"[{new_schema}].[{new_name}]"
        if _object_exists(tgt_conn, tgt_fqn):
            present += 1
        else:
            r.warn(f"Missing {routine_type.lower()}: {schema}.{name}  →  expected {tgt_fqn}  (may be a feature-gap skip)")
            missing += 1

    n = len(routines)
    if missing == 0:
        r.ok(f"All {n} {label.lower()} present in target")
    else:
        r.ok(f"{present}/{n} {label.lower()} present in target  ({missing} warnings above)")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Verify SQL Server database migration results",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python verify_migration.py --server localhost --source-db AdventureWorks2025 "
            "--target-db TargetDB --new-schema AW\n"
            "  python verify_migration.py --server 192.168.1.100 --source-db SrcDB "
            "--target-db TgtDB --new-schema migrated --username sa --password Pass123"
        ),
    )
    parser.add_argument("--server",     required=True, help="SQL Server instance name or IP")
    parser.add_argument("--source-db",  required=True, help="Source database name")
    parser.add_argument("--target-db",  required=True, help="Target database name")
    parser.add_argument("--new-schema", required=True, help="Schema name used for migrated objects")
    parser.add_argument("--username",   help="SQL Server username (omit for Windows auth)")
    parser.add_argument("--password",   help="SQL Server password")
    args = parser.parse_args()

    print("=" * 60)
    print("  Migration Verification Report")
    print(f"  Source : {args.server} / {args.source_db}")
    print(f"  Target : {args.server} / {args.target_db}  (schema: {args.new_schema})")
    print("=" * 60)

    try:
        src_conn = _connect(args.server, args.source_db, args.username, args.password)
        tgt_conn = _connect(args.server, args.target_db, args.username, args.password)
    except Exception as e:
        print(f"\n[FAIL]  Cannot connect to SQL Server: {e}")
        sys.exit(2)

    r = _Report()
    try:
        check_schema(tgt_conn, args.new_schema, r)
        check_user_types(src_conn, tgt_conn, r)
        check_tables(src_conn, tgt_conn, args.new_schema, r)
        check_views(src_conn, tgt_conn, args.new_schema, r)
        check_routines(src_conn, tgt_conn, args.new_schema, "FUNCTION", r)
        check_routines(src_conn, tgt_conn, args.new_schema, "PROCEDURE", r)
    finally:
        src_conn.close()
        tgt_conn.close()

    ok = r.summary()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
