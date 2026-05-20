# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

A single-file Python CLI tool that migrates SQL Server database objects (tables, views, functions, stored procedures) from one database to another on the same server instance, applying automatic schema and name renaming in the process.

## Commands

```bash
# Install dependencies (requires ODBC Driver 17 for SQL Server on the host)
pip install -r requirements.txt

# Run migration — Windows authentication
python migrate_mssql_database.py --server localhost --source-db SourceDB --target-db TargetDB --new-schema migrated

# Run migration — SQL Server authentication
python migrate_mssql_database.py --server 192.168.1.100 --source-db SourceDB --target-db TargetDB --new-schema migrated --username sa --password YourPassword123

# Run with exclusion list and debug logging
python migrate_mssql_database.py --server localhost --source-db SourceDB --target-db TargetDB --new-schema migrated --excluded-objects excluded.txt --debug

# Run all tests (no external DB required — tests use mocks)
python -m unittest discover -v

# Run a single test class or method
python -m unittest test_migrate.TestMSSQLMigrator -v
python -m unittest test_migrate.TestMSSQLMigrator.test_rename_object_dbo_schema -v
```

## Architecture

All logic is in [migrate_mssql_database.py](migrate_mssql_database.py). Two classes:

**`MigrationConfig`** — dataclass holding connection parameters: server, source/target DB names, new schema name, optional SQL auth credentials, optional exclusion file path.

**`MSSQLMigrator`** — the core engine. Its `migrate()` method opens two `pyodbc` connections (source and target) and runs the pipeline in dependency order: tables → views → functions → stored procedures.

For each object the migrator:
1. Fetches DDL via `sp_helptext` (tables/views) or `OBJECT_DEFINITION()` (routines)
2. Rewrites the `CREATE` statement header using regex to use the new name
3. Calls `_update_object_references()` to rewrite cross-object references in the body
4. Executes the rewritten DDL on the target, with per-object commit/rollback

**Renaming rule** (`_rename_object`) — all objects land in a single target schema (`--new-schema`), with the original schema prepended to the object name:
- `dbo.Customers` → `[migrated].[dbo_Customers]`
- `Person.Address` → `[migrated].[Person_Address]`

**Reference rewriting** (`_update_object_references`) — relies on `self.object_mapping` being populated by earlier phases. Because tables are migrated first, their mappings exist when views/functions/procedures are processed, enabling reference rewrites in those bodies. Both bracketed (`[schema].[name]`) and unbracketed (`schema.name`) forms are handled via regex.

**System object filtering** — objects in `sys`/`INFORMATION_SCHEMA` schemas and names prefixed with `sp_`, `xp_`, `ms_`, `dt_` are skipped automatically. Additional exclusions can be supplied as a plain-text file (one object name per line).

## Known limitation

`sp_helptext` is used to fetch table/view definitions, but for plain tables it returns nothing useful — SQL Server does not store a `CREATE TABLE` script retrievable this way. The script may silently skip tables or produce empty definitions for them. Stored procedure and function bodies are retrieved correctly via `OBJECT_DEFINITION()`.
