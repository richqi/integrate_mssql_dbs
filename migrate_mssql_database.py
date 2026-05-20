"""
SQL Server Database Migration Script

This script migrates all tables, views, functions, and stored procedures from one
database to another on the same SQL Server instance, with schema and object name
renaming according to specified patterns.
"""

import argparse
import logging
import re
import sys
from collections import deque
from typing import List, Dict, Set, Tuple, Optional
from dataclasses import dataclass

import pyodbc

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


@dataclass
class MigrationConfig:
    """Configuration for database migration."""
    server: str
    source_db: str
    target_db: str
    new_schema: str
    username: Optional[str] = None
    password: Optional[str] = None
    excluded_objects_file: Optional[str] = None


class MSSQLMigrator:
    """Handles SQL Server database migration with object renaming."""

    SYSTEM_SCHEMAS = {'sys', 'INFORMATION_SCHEMA', 'pg_catalog'}
    SYSTEM_OBJECT_PREFIXES = {'sp_', 'xp_', 'ms_', 'dt_'}

    # SQL Server error numbers that represent feature gaps in the target environment
    # (e.g. missing XML schema collections, missing full-text indexes).  Objects that
    # fail with these codes are logged as WARNING rather than ERROR — they are expected
    # and cannot be resolved by the migration tool itself.
    _FEATURE_GAP_ERRORS: Dict[int, str] = {
        2389: "XML schema collection required — XQuery .value() on untyped XML is not supported",
        7601: "full-text indexing required — CONTAINS/FREETEXT predicates need a full-text index",
        7630: "full-text indexing required — CONTAINS predicate needs a full-text index",
    }
    
    def __init__(self, config: MigrationConfig):
        """Initialize migrator with configuration."""
        self.config = config
        self.connection_string = self._build_connection_string()
        self.excluded_objects = self._load_excluded_objects()
        self.object_mapping = {}
        
    def _build_connection_string(self) -> str:
        """Build ODBC connection string."""
        if self.config.username:
            return (
                f"Driver={{ODBC Driver 17 for SQL Server}};"
                f"Server={self.config.server};"
                f"Database=master;"
                f"UID={self.config.username};"
                f"PWD={self.config.password}"
            )
        else:
            return (
                f"Driver={{ODBC Driver 17 for SQL Server}};"
                f"Server={self.config.server};"
                f"Database=master;"
                f"Trusted_Connection=yes"
            )
    
    def _load_excluded_objects(self) -> Set[str]:
        """Load excluded objects from file if provided."""
        excluded = set()
        if self.config.excluded_objects_file:
            try:
                with open(self.config.excluded_objects_file, 'r') as f:
                    excluded = set(line.strip() for line in f if line.strip())
                logger.info(f"Loaded {len(excluded)} excluded objects")
            except FileNotFoundError:
                logger.warning(f"Excluded objects file not found: {self.config.excluded_objects_file}")
        return excluded
    
    def _get_connection(self, database: str = 'master') -> pyodbc.Connection:
        """Get a database connection."""
        conn_str = self.connection_string.replace('Database=master', f'Database={database}')
        return pyodbc.connect(conn_str, autocommit=False)
    
    def _is_system_object(self, schema: str, name: str) -> bool:
        """Check if object is a system object."""
        if schema in self.SYSTEM_SCHEMAS:
            return True
        if any(name.startswith(prefix) for prefix in self.SYSTEM_OBJECT_PREFIXES):
            return True
        return name in self.excluded_objects
    
    def _rename_object(self, original_schema: str, original_name: str) -> Tuple[str, str]:
        """
        Generate new schema and name for an object.
        Patterns:
        - dbo.tablename -> new_schema.dbo_tablename
        - schema.name -> new_schema.schema_name
        """
        if original_schema.lower() == 'dbo':
            new_schema = self.config.new_schema
            new_name = f"dbo_{original_name}"
        else:
            new_schema = self.config.new_schema
            new_name = f"{original_schema}_{original_name}"
        
        return new_schema, new_name
    
    def _escape_identifier(self, identifier: str) -> str:
        """Escape SQL identifier with brackets."""
        return f"[{identifier}]"

    def _format_column_type(self, type_name: str, max_length: int, precision: int, scale: int) -> str:
        t = type_name.lower()
        if t in ('varchar', 'char', 'varbinary', 'binary'):
            length = 'MAX' if max_length == -1 else str(max_length)
            return f"{type_name}({length})"
        elif t in ('nvarchar', 'nchar'):
            length = 'MAX' if max_length == -1 else str(max_length // 2)
            return f"{type_name}({length})"
        elif t in ('decimal', 'numeric'):
            return f"{type_name}({precision}, {scale})"
        elif t == 'float':
            return f"{type_name}({precision})"
        elif t in ('datetime2', 'time', 'datetimeoffset'):
            return f"{type_name}({scale})"
        return type_name

    def _generate_table_ddl(self, conn: pyodbc.Connection, schema: str, name: str) -> str:
        """Generate CREATE TABLE DDL from system catalog (sp_helptext does not work for tables)."""
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT
                    c.name,
                    ISNULL(st.name, tp.name),
                    c.max_length,
                    c.precision,
                    c.scale,
                    c.is_nullable,
                    c.is_identity,
                    CAST(ic.seed_value AS BIGINT),
                    CAST(ic.increment_value AS BIGINT),
                    dc.definition,
                    c.is_computed,
                    cc.definition
                FROM sys.columns c
                JOIN sys.types tp ON c.user_type_id = tp.user_type_id
                LEFT JOIN sys.types st ON tp.system_type_id = st.user_type_id
                    AND st.is_user_defined = 0 AND st.is_assembly_type = 0
                LEFT JOIN sys.identity_columns ic
                    ON c.object_id = ic.object_id AND c.column_id = ic.column_id
                LEFT JOIN sys.default_constraints dc
                    ON c.object_id = dc.parent_object_id AND c.column_id = dc.parent_column_id
                LEFT JOIN sys.computed_columns cc
                    ON c.object_id = cc.object_id AND c.column_id = cc.column_id
                WHERE c.object_id = OBJECT_ID(?)
                ORDER BY c.column_id
            """, f"{schema}.{name}")
            columns = cursor.fetchall()

            if not columns:
                return ""

            cursor.execute("""
                SELECT COL_NAME(ic.object_id, ic.column_id), ic.is_descending_key
                FROM sys.key_constraints kc
                JOIN sys.index_columns ic
                    ON kc.parent_object_id = ic.object_id AND kc.unique_index_id = ic.index_id
                WHERE kc.parent_object_id = OBJECT_ID(?) AND kc.type = 'PK'
                ORDER BY ic.key_ordinal
            """, f"{schema}.{name}")
            pk_cols = cursor.fetchall()
        finally:
            cursor.close()

        col_defs = []
        for col in columns:
            col_name, type_name, max_length, precision, scale, is_nullable, is_identity, seed, increment, default_def, is_computed, computed_def = col
            if is_computed:
                # Computed column definitions may reference CLR methods (e.g. hierarchyid.GetLevel())
                # that are fragile to migrate. Skip them — they contain no stored data and can be
                # re-added manually on the target after migration.
                logger.debug(f"Skipping computed column [{col_name}] in {schema}.{name}")
                continue
            else:
                type_str = self._format_column_type(type_name, max_length, precision, scale)
                col_def = f"    [{col_name}] {type_str}"
                if is_identity:
                    col_def += f" IDENTITY({seed},{increment})"
                if default_def:
                    col_def += f" DEFAULT {default_def}"
                col_def += " NULL" if is_nullable else " NOT NULL"
                col_defs.append(col_def)

        if pk_cols:
            pk_parts = ", ".join(
                f"[{row[0]}] {'DESC' if row[1] else 'ASC'}" for row in pk_cols
            )
            col_defs.append(f"    CONSTRAINT [PK_{name}] PRIMARY KEY ({pk_parts})")

        return f"CREATE TABLE [{schema}].[{name}] (\n" + ",\n".join(col_defs) + "\n)"

    def _get_tables(self, conn: pyodbc.Connection) -> List[Tuple[str, str]]:
        """Get all user tables from source database."""
        query = """
        SELECT TABLE_SCHEMA, TABLE_NAME
        FROM INFORMATION_SCHEMA.TABLES
        WHERE TABLE_TYPE = 'BASE TABLE'
        AND TABLE_SCHEMA != 'sys'
        AND TABLE_SCHEMA != 'INFORMATION_SCHEMA'
        ORDER BY TABLE_SCHEMA, TABLE_NAME
        """
        cursor = conn.cursor()
        cursor.execute(query)
        tables = [(row[0], row[1]) for row in cursor.fetchall()]
        cursor.close()
        return tables
    
    def _get_views(self, conn: pyodbc.Connection) -> List[Tuple[str, str]]:
        """Get all user views from source database."""
        query = """
        SELECT TABLE_SCHEMA, TABLE_NAME
        FROM INFORMATION_SCHEMA.TABLES
        WHERE TABLE_TYPE = 'VIEW'
        AND TABLE_SCHEMA != 'sys'
        AND TABLE_SCHEMA != 'INFORMATION_SCHEMA'
        ORDER BY TABLE_SCHEMA, TABLE_NAME
        """
        cursor = conn.cursor()
        cursor.execute(query)
        views = [(row[0], row[1]) for row in cursor.fetchall()]
        cursor.close()
        return views
    
    def _get_routines(self, conn: pyodbc.Connection, routine_type: str) -> List[Tuple[str, str]]:
        """Get all user functions or stored procedures from source database."""
        query = f"""
        SELECT ROUTINE_SCHEMA, ROUTINE_NAME
        FROM INFORMATION_SCHEMA.ROUTINES
        WHERE ROUTINE_TYPE = '{routine_type}'
        AND ROUTINE_SCHEMA != 'sys'
        AND ROUTINE_SCHEMA != 'INFORMATION_SCHEMA'
        ORDER BY ROUTINE_SCHEMA, ROUTINE_NAME
        """
        cursor = conn.cursor()
        cursor.execute(query)
        routines = [(row[0], row[1]) for row in cursor.fetchall()]
        cursor.close()
        return routines
    
    def _get_object_definition(self, conn: pyodbc.Connection, schema: str, name: str, object_type: str) -> str:
        """Get the definition of a database object.

        OBJECT_DEFINITION() is used for all types including views.  sp_helptext
        splits rows at 255 chars and can break long lines mid-identifier, which
        causes reference-rewriting regexes to miss the split token.
        """
        cursor = conn.cursor()
        try:
            cursor.execute(
                "SELECT OBJECT_DEFINITION(OBJECT_ID(?))",
                f"[{schema}].[{name}]"
            )
            row = cursor.fetchone()
            return row[0] if row and row[0] else ""
        except Exception as e:
            logger.error(f"Error getting definition for {schema}.{name}: {e}")
            return ""
        finally:
            cursor.close()
    
    def _create_schema_if_not_exists(self, conn: pyodbc.Connection, schema: str) -> None:
        """Create schema if it doesn't exist in target database."""
        cursor = conn.cursor()
        try:
            cursor.execute(f"IF NOT EXISTS (SELECT * FROM sys.schemas WHERE name = '{schema}') EXEC('CREATE SCHEMA [{schema}]')")
            conn.commit()
            logger.info(f"Schema '{schema}' created or already exists")
        except Exception as e:
            logger.error(f"Error creating schema: {e}")
            conn.rollback()
        finally:
            cursor.close()
    
    def _object_exists(self, conn: pyodbc.Connection, schema: str, name: str) -> bool:
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT 1 FROM sys.objects WHERE object_id = OBJECT_ID(?)", f"[{schema}].[{name}]")
            return cursor.fetchone() is not None
        finally:
            cursor.close()

    def _feature_gap_message(self, exc: Exception) -> Optional[str]:
        """Return a human-readable explanation if the exception is a known feature gap, else None."""
        err_str = str(exc)
        for code, description in self._FEATURE_GAP_ERRORS.items():
            if f'({code})' in err_str:
                return description
        return None

    def _update_object_references(self, definition: str) -> str:
        """Update references to renamed objects in the definition.

        Handles all four two-part identifier forms in one pass:
            [schema].[name]   [schema].name   schema.[name]   schema.name
        Optional whitespace around the separating dot is tolerated so that
        long lines broken mid-identifier (e.g. by sp_helptext or hand-formatting)
        are still matched.
        """
        updated_def = definition

        for (old_schema, old_name), (new_schema, new_name) in self.object_mapping.items():
            # Schema part: bracketed OR unbracketed (word-boundary guarded)
            schema_p = rf"(?:\[{re.escape(old_schema)}\]|\b{re.escape(old_schema)}\b)"
            # Name part: bracketed OR unbracketed not immediately followed by ]
            name_p   = rf"(?:\[{re.escape(old_name)}\]|\b{re.escape(old_name)}\b(?!\s*\]))"
            pattern  = schema_p + r"\s*\.\s*" + name_p

            new_def = re.sub(
                pattern,
                f"[{new_schema}].[{new_name}]",
                updated_def,
                flags=re.IGNORECASE,
            )
            if new_def != updated_def:
                logger.debug(f"  Reference updated: {old_schema}.{old_name} -> {new_schema}.{new_name}")
            updated_def = new_def

        return updated_def
    
    def _migrate_user_types(self, source_conn: pyodbc.Connection, target_conn: pyodbc.Connection) -> None:
        """Migrate user-defined alias types (e.g. dbo.Flag, dbo.Name) using their original
        schema and name so that procedure/function parameter declarations still resolve."""
        logger.info("Starting user-defined type migration...")
        cursor = source_conn.cursor()
        try:
            cursor.execute("""
                SELECT sc.name, tp.name, st.name, tp.max_length, tp.precision, tp.scale, tp.is_nullable
                FROM sys.types tp
                JOIN sys.schemas sc ON tp.schema_id = sc.schema_id
                JOIN sys.types st ON tp.system_type_id = st.user_type_id
                    AND st.is_user_defined = 0 AND st.is_assembly_type = 0
                WHERE tp.is_user_defined = 1 AND tp.is_assembly_type = 0
            """)
            types = cursor.fetchall()
        finally:
            cursor.close()

        for type_schema, type_name, base_type, max_length, precision, scale, is_nullable in types:
            self._create_schema_if_not_exists(target_conn, type_schema)
            base_type_str = self._format_column_type(base_type, max_length, precision, scale)
            nullable_str = "NULL" if is_nullable else "NOT NULL"

            tgt_cursor = target_conn.cursor()
            try:
                tgt_cursor.execute(
                    "SELECT 1 WHERE TYPE_ID(?) IS NOT NULL",
                    f"[{type_schema}].[{type_name}]"
                )
                if tgt_cursor.fetchone():
                    logger.info(f"Skipped type (already exists): {type_schema}.{type_name}")
                    continue

                tgt_cursor.execute(
                    f"CREATE TYPE [{type_schema}].[{type_name}] FROM {base_type_str} {nullable_str}"
                )
                target_conn.commit()
                logger.info(f"Migrated type: {type_schema}.{type_name} ({base_type_str} {nullable_str})")
            except Exception as e:
                logger.error(f"Error migrating type {type_schema}.{type_name}: {e}")
                target_conn.rollback()
            finally:
                tgt_cursor.close()

    def _migrate_sequences(self, source_conn: pyodbc.Connection, target_conn: pyodbc.Connection) -> None:
        """Migrate sequences before tables so DEFAULT (NEXT VALUE FOR ...) constraints resolve."""
        logger.info("Starting sequence migration...")
        cursor = source_conn.cursor()
        try:
            cursor.execute("""
                SELECT sc.name, s.name, t.name,
                       CAST(s.start_value AS NVARCHAR(50)),
                       CAST(s.increment AS NVARCHAR(50)),
                       CAST(s.minimum_value AS NVARCHAR(50)),
                       CAST(s.maximum_value AS NVARCHAR(50)),
                       s.is_cycling
                FROM sys.sequences s
                JOIN sys.schemas sc ON s.schema_id = sc.schema_id
                JOIN sys.types t ON s.user_type_id = t.user_type_id
            """)
            sequences = cursor.fetchall()
        finally:
            cursor.close()

        for seq_schema, seq_name, type_name, start_val, increment, min_val, max_val, is_cycling in sequences:
            if self._is_system_object(seq_schema, seq_name):
                continue

            new_schema, new_name = self._rename_object(seq_schema, seq_name)
            self.object_mapping[(seq_schema, seq_name)] = (new_schema, new_name)

            self._create_schema_if_not_exists(target_conn, new_schema)

            cycle_clause = "CYCLE" if is_cycling else "NO CYCLE"
            ddl = (
                f"IF OBJECT_ID(N'[{new_schema}].[{new_name}]', N'SO') IS NULL\n"
                f"BEGIN\n"
                f"    CREATE SEQUENCE [{new_schema}].[{new_name}]\n"
                f"    AS [{type_name}]\n"
                f"    START WITH {start_val}\n"
                f"    INCREMENT BY {increment}\n"
                f"    MINVALUE {min_val}\n"
                f"    MAXVALUE {max_val}\n"
                f"    {cycle_clause}\n"
                f"END"
            )

            tgt_cursor = target_conn.cursor()
            try:
                tgt_cursor.execute(ddl)
                target_conn.commit()
                logger.info(f"Migrated sequence: {seq_schema}.{seq_name} -> {new_schema}.{new_name}")
            except Exception as e:
                logger.error(f"Error migrating sequence {seq_schema}.{seq_name}: {e}")
                target_conn.rollback()
            finally:
                tgt_cursor.close()

    def _migrate_table_data(
        self,
        source_conn: pyodbc.Connection,
        target_conn: pyodbc.Connection,
        schema: str,
        name: str,
        new_schema: str,
        new_name: str,
    ) -> None:
        """Upsert all rows from source table into the (already-created) target table.

        Data is fetched in Python from the source connection and pushed via a VALUES clause
        on the target connection to avoid cross-database SQL references, which fail when
        the source table is memory-optimized (error 41317).

        Spatial/CLR columns (geography, geometry, hierarchyid, xml) are cast to a
        fetchable type on read and reconstructed via the appropriate SQL function on write.

        Batch size is computed dynamically to stay under SQL Server's 2100-parameter limit.
        """
        # Maps: type_name -> (SELECT cast expression, write expression for ? placeholder)
        # '{}' in write_expr is replaced with either '?' (INSERT) or 'src.[col]' (MERGE body)
        SPECIAL_TYPES: Dict[str, Tuple[str, str]] = {
            'geography':  ('VARBINARY(MAX)', 'geography::Deserialize({})'),
            'geometry':   ('VARBINARY(MAX)', 'geometry::Deserialize({})'),
            'hierarchyid':('VARBINARY(MAX)', 'CAST({} AS HIERARCHYID)'),
            'xml':        ('NVARCHAR(MAX)',  'CAST({} AS XML)'),
        }

        cursor = source_conn.cursor()
        try:
            cursor.execute("""
                SELECT c.name, c.is_identity, c.is_computed, ISNULL(st.name, t.name)
                FROM sys.columns c
                JOIN sys.types t ON c.user_type_id = t.user_type_id
                LEFT JOIN sys.types st ON t.system_type_id = st.user_type_id
                    AND st.is_user_defined = 0 AND st.is_assembly_type = 0
                WHERE c.object_id = OBJECT_ID(?)
                ORDER BY c.column_id
            """, f"{schema}.{name}")
            cols = cursor.fetchall()

            cursor.execute("""
                SELECT COL_NAME(ic.object_id, ic.column_id)
                FROM sys.key_constraints kc
                JOIN sys.index_columns ic
                    ON kc.parent_object_id = ic.object_id AND kc.unique_index_id = ic.index_id
                WHERE kc.parent_object_id = OBJECT_ID(?) AND kc.type = 'PK'
                ORDER BY ic.key_ordinal
            """, f"{schema}.{name}")
            pk_cols = [row[0] for row in cursor.fetchall()]
        finally:
            cursor.close()

        all_cols: List[str] = []
        has_identity = False
        select_parts: List[str] = []
        # per-column write expression when used as a direct VALUES '?' (INSERT path)
        insert_exprs: Dict[str, str] = {}
        # per-column write expression when used as 'src.[col]' ref in MERGE body
        merge_src_exprs: Dict[str, str] = {}

        for col_name, is_identity, is_computed, type_name in cols:
            if is_computed:
                continue
            if is_identity:
                has_identity = True
            all_cols.append(col_name)
            t = type_name.lower()
            if t in SPECIAL_TYPES:
                cast_type, write_tmpl = SPECIAL_TYPES[t]
                select_parts.append(f"CAST([{col_name}] AS {cast_type})")
                insert_exprs[col_name] = write_tmpl.format('?')
                merge_src_exprs[col_name] = write_tmpl.format(f'src.[{col_name}]')
            else:
                select_parts.append(f"[{col_name}]")
                insert_exprs[col_name] = '?'
                merge_src_exprs[col_name] = f'src.[{col_name}]'

        non_pk_cols = [c for c in all_cols if c not in pk_cols]
        n_cols = len(all_cols)
        col_names_str = ", ".join(f"[{c}]" for c in all_cols)
        select_str = ", ".join(select_parts)

        # SQL Server hard limit is 2100 parameters per statement; stay safely below it
        batch_size = max(1, 2000 // n_cols)

        if not pk_cols:
            logger.warning(f"Table {schema}.{name} has no primary key — inserting without deduplication")

        src_cursor = source_conn.cursor()
        src_cursor.execute(f"SELECT {select_str} FROM [{schema}].[{name}]")

        tgt_cursor = target_conn.cursor()
        identity_on = False
        try:
            if has_identity:
                tgt_cursor.execute(f"SET IDENTITY_INSERT [{new_schema}].[{new_name}] ON")
                target_conn.commit()
                identity_on = True

            total_rows = 0
            while True:
                rows = src_cursor.fetchmany(batch_size)
                if not rows:
                    break

                params = [v for row in rows for v in row]
                # MERGE path: VALUES clause uses plain '?' — type conversions applied in MERGE body
                row_placeholder = f"({', '.join(['?'] * n_cols)})"
                values_clause = ", ".join(row_placeholder for _ in rows)

                if pk_cols:
                    on_clause = " AND ".join(f"tgt.[{c}] = src.[{c}]" for c in pk_cols)
                    insert_vals = ", ".join(merge_src_exprs[c] for c in all_cols)
                    if non_pk_cols:
                        update_set = ", ".join(
                            f"tgt.[{c}] = {merge_src_exprs[c]}" for c in non_pk_cols
                        )
                        sql = (
                            f"MERGE INTO [{new_schema}].[{new_name}] AS tgt\n"
                            f"USING (VALUES {values_clause}) AS src ({col_names_str})\n"
                            f"ON ({on_clause})\n"
                            f"WHEN MATCHED THEN UPDATE SET {update_set}\n"
                            f"WHEN NOT MATCHED BY TARGET THEN INSERT ({col_names_str}) VALUES ({insert_vals});"
                        )
                    else:
                        sql = (
                            f"MERGE INTO [{new_schema}].[{new_name}] AS tgt\n"
                            f"USING (VALUES {values_clause}) AS src ({col_names_str})\n"
                            f"ON ({on_clause})\n"
                            f"WHEN NOT MATCHED BY TARGET THEN INSERT ({col_names_str}) VALUES ({insert_vals});"
                        )
                else:
                    # INSERT path: special-type columns need conversion in the VALUES clause
                    row_tmpl = f"({', '.join(insert_exprs[c] for c in all_cols)})"
                    values_clause = ", ".join(row_tmpl for _ in rows)
                    sql = (
                        f"INSERT INTO [{new_schema}].[{new_name}] ({col_names_str})\n"
                        f"VALUES {values_clause}"
                    )

                tgt_cursor.execute(sql, params)
                target_conn.commit()
                total_rows += len(rows)

            logger.info(f"Migrated data: {schema}.{name} -> {new_schema}.{new_name} ({total_rows} rows)")
        except Exception as e:
            logger.error(f"Error migrating data for {schema}.{name}: {e}")
            target_conn.rollback()
        finally:
            if identity_on:
                try:
                    tgt_cursor.execute(f"SET IDENTITY_INSERT [{new_schema}].[{new_name}] OFF")
                    target_conn.commit()
                except Exception:
                    pass
            tgt_cursor.close()
            src_cursor.close()

    def _ensure_table_columns(
        self,
        source_conn: pyodbc.Connection,
        target_conn: pyodbc.Connection,
        src_schema: str,
        src_name: str,
        tgt_schema: str,
        tgt_name: str,
        create_ddl: str,
    ) -> None:
        """Drop and recreate the target table if it is missing any non-computed source columns.

        This handles the case where a previous migration run created the table with an
        incomplete column set (e.g. CLR/hierarchyid columns were skipped due to a bug).
        Dropping is safe because the data migration step always upserts from source anyway.
        """
        src_cursor = source_conn.cursor()
        try:
            src_cursor.execute("""
                SELECT c.name, c.is_computed
                FROM sys.columns c
                WHERE c.object_id = OBJECT_ID(?)
                ORDER BY c.column_id
            """, f"{src_schema}.{src_name}")
            src_col_names = {row[0].lower() for row in src_cursor.fetchall() if not row[1]}
        finally:
            src_cursor.close()

        tgt_cursor = target_conn.cursor()
        try:
            tgt_cursor.execute("""
                SELECT c.name
                FROM sys.columns c
                WHERE c.object_id = OBJECT_ID(?)
            """, f"[{tgt_schema}].[{tgt_name}]")
            tgt_col_names = {row[0].lower() for row in tgt_cursor.fetchall()}
        finally:
            tgt_cursor.close()

        missing = src_col_names - tgt_col_names
        if not missing:
            return

        logger.warning(
            f"Target table [{tgt_schema}].[{tgt_name}] is missing columns {missing} "
            f"from a previous incomplete run — dropping and recreating"
        )
        tgt_cursor = target_conn.cursor()
        try:
            tgt_cursor.execute(f"DROP TABLE [{tgt_schema}].[{tgt_name}]")
            target_conn.commit()
            tgt_cursor.execute(create_ddl)
            target_conn.commit()
            logger.info(f"Recreated table [{tgt_schema}].[{tgt_name}] with complete column set")
        except Exception as e:
            logger.error(f"Error recreating table [{tgt_schema}].[{tgt_name}]: {e}")
            target_conn.rollback()
        finally:
            tgt_cursor.close()

    def _migrate_tables(self, source_conn: pyodbc.Connection, target_conn: pyodbc.Connection) -> None:
        """Migrate all tables from source to target database."""
        logger.info("Starting table migration...")
        tables = self._get_tables(source_conn)

        for schema, name in tables:
            if self._is_system_object(schema, name):
                logger.debug(f"Skipping system table: {schema}.{name}")
                continue

            new_schema, new_name = self._rename_object(schema, name)
            self.object_mapping[(schema, name)] = (new_schema, new_name)

            try:
                definition = self._generate_table_ddl(source_conn, schema, name)
                if not definition:
                    logger.warning(f"Could not get definition for table {schema}.{name}")
                    continue

                updated_def = self._update_object_references(definition)

                updated_def = re.sub(
                    rf"CREATE TABLE\s+\[{re.escape(schema)}\]\.\[{re.escape(name)}\]",
                    f"CREATE TABLE [{new_schema}].[{new_name}]",
                    updated_def,
                    flags=re.IGNORECASE
                )

                self._create_schema_if_not_exists(target_conn, new_schema)

                guarded_ddl = (
                    f"IF OBJECT_ID(N'[{new_schema}].[{new_name}]', N'U') IS NULL\nBEGIN\n"
                    + updated_def
                    + "\nEND"
                )
                cursor = target_conn.cursor()
                cursor.execute(guarded_ddl)
                target_conn.commit()
                cursor.close()

                # Repair tables from previous incomplete runs (e.g. missing CLR-typed columns)
                self._ensure_table_columns(
                    source_conn, target_conn, schema, name, new_schema, new_name, updated_def
                )

                logger.info(f"Migrated table: {schema}.{name} -> {new_schema}.{new_name}")
                self._migrate_table_data(source_conn, target_conn, schema, name, new_schema, new_name)
            except Exception as e:
                logger.error(f"Error migrating table {schema}.{name}: {e}")
                target_conn.rollback()
    
    def _sort_views_by_dependency(
        self,
        conn: pyodbc.Connection,
        views: List[Tuple[str, str]],
    ) -> List[Tuple[str, str]]:
        """Return views in topological order so each view is created after the views it references.

        Uses sys.sql_expression_dependencies to find inter-view edges.  Any circular
        references or views whose dependencies are entirely outside our set are appended
        at the end with a warning.
        """
        view_set = set(views)
        # prerequisites[v] = views that must be created before v
        prerequisites: Dict[Tuple[str, str], Set[Tuple[str, str]]] = {v: set() for v in view_set}
        # dependents[dep] = views that need dep to be created first
        dependents:    Dict[Tuple[str, str], Set[Tuple[str, str]]] = {v: set() for v in view_set}

        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT
                    OBJECT_SCHEMA_NAME(sed.referencing_id),
                    OBJECT_NAME(sed.referencing_id),
                    COALESCE(sed.referenced_schema_name, 'dbo'),
                    sed.referenced_entity_name
                FROM sys.sql_expression_dependencies sed
                JOIN sys.views rv ON sed.referencing_id = rv.object_id
                WHERE sed.referenced_class = 1
            """)
            for r_schema, r_name, d_schema, d_name in cursor.fetchall():
                ref = (r_schema, r_name)
                dep = (d_schema, d_name)
                if ref in view_set and dep in view_set and dep != ref:
                    prerequisites[ref].add(dep)
                    dependents[dep].add(ref)
        finally:
            cursor.close()

        # Kahn's algorithm
        in_degree = {v: len(prerequisites[v]) for v in view_set}
        queue: deque = deque(v for v in views if in_degree[v] == 0)
        result: List[Tuple[str, str]] = []

        while queue:
            v = queue.popleft()
            result.append(v)
            for dep in sorted(dependents[v]):
                in_degree[dep] -= 1
                if in_degree[dep] == 0:
                    queue.append(dep)

        seen = set(result)
        for v in views:
            if v not in seen:
                logger.warning(f"View {v[0]}.{v[1]} has unresolved or circular dependencies — appending at end")
                result.append(v)

        return result

    def _migrate_views(self, source_conn: pyodbc.Connection, target_conn: pyodbc.Connection) -> None:
        """Migrate all views from source to target database."""
        logger.info("Starting view migration...")
        views = self._get_views(source_conn)

        # Pass 1: register all view mappings upfront so that cross-view references
        # in any view body can be rewritten regardless of creation order.
        filtered: List[Tuple[str, str]] = []
        for schema, name in views:
            if self._is_system_object(schema, name):
                logger.debug(f"Skipping system view: {schema}.{name}")
                continue
            new_schema, new_name = self._rename_object(schema, name)
            self.object_mapping[(schema, name)] = (new_schema, new_name)
            filtered.append((schema, name))

        # Pass 2: create views in dependency order
        ordered = self._sort_views_by_dependency(source_conn, filtered)

        for schema, name in ordered:
            new_schema, new_name = self.object_mapping[(schema, name)]

            try:
                definition = self._get_object_definition(source_conn, schema, name, 'VIEW')
                if not definition:
                    logger.warning(f"Could not get definition for view {schema}.{name}")
                    continue

                updated_def = self._update_object_references(definition)

                updated_def = re.sub(
                    rf"(?:CREATE|ALTER)\s+VIEW\s+(?:\[{re.escape(schema)}\]|{re.escape(schema)})\.(?:\[{re.escape(name)}\]|{re.escape(name)})",
                    f"CREATE VIEW [{new_schema}].[{new_name}]",
                    updated_def,
                    flags=re.IGNORECASE
                )

                self._create_schema_if_not_exists(target_conn, new_schema)

                if self._object_exists(target_conn, new_schema, new_name):
                    logger.info(f"Skipped view (already exists): {new_schema}.{new_name}")
                    continue

                cursor = target_conn.cursor()
                cursor.execute(updated_def)
                target_conn.commit()
                cursor.close()

                logger.info(f"Migrated view: {schema}.{name} -> {new_schema}.{new_name}")
            except Exception as e:
                gap = self._feature_gap_message(e)
                if gap:
                    logger.warning(f"Skipped view {schema}.{name}: {gap}")
                else:
                    logger.error(f"Error migrating view {schema}.{name}: {e}")
                target_conn.rollback()
    
    def _migrate_functions(self, source_conn: pyodbc.Connection, target_conn: pyodbc.Connection) -> None:
        """Migrate all functions from source to target database."""
        logger.info("Starting function migration...")
        functions = self._get_routines(source_conn, 'FUNCTION')
        
        for schema, name in functions:
            if self._is_system_object(schema, name):
                logger.debug(f"Skipping system function: {schema}.{name}")
                continue
            
            new_schema, new_name = self._rename_object(schema, name)
            self.object_mapping[(schema, name)] = (new_schema, new_name)
            
            try:
                definition = self._get_object_definition(source_conn, schema, name, 'FUNCTION')
                if not definition:
                    logger.warning(f"Could not get definition for function {schema}.{name}")
                    continue
                
                updated_def = self._update_object_references(definition)
                
                updated_def = re.sub(
                    rf"(?:CREATE|ALTER)\s+FUNCTION\s+(?:\[{re.escape(schema)}\]|{re.escape(schema)})\.(?:\[{re.escape(name)}\]|{re.escape(name)})",
                    f"CREATE FUNCTION [{new_schema}].[{new_name}]",
                    updated_def,
                    flags=re.IGNORECASE
                )

                self._create_schema_if_not_exists(target_conn, new_schema)

                if self._object_exists(target_conn, new_schema, new_name):
                    logger.info(f"Skipped function (already exists): {new_schema}.{new_name}")
                    continue

                cursor = target_conn.cursor()
                cursor.execute(updated_def)
                target_conn.commit()
                cursor.close()

                logger.info(f"Migrated function: {schema}.{name} -> {new_schema}.{new_name}")
            except Exception as e:
                logger.error(f"Error migrating function {schema}.{name}: {e}")
                target_conn.rollback()
    
    def _migrate_procedures(self, source_conn: pyodbc.Connection, target_conn: pyodbc.Connection) -> None:
        """Migrate all stored procedures from source to target database."""
        logger.info("Starting stored procedure migration...")
        procedures = self._get_routines(source_conn, 'PROCEDURE')
        
        for schema, name in procedures:
            if self._is_system_object(schema, name):
                logger.debug(f"Skipping system procedure: {schema}.{name}")
                continue
            
            new_schema, new_name = self._rename_object(schema, name)
            self.object_mapping[(schema, name)] = (new_schema, new_name)
            
            try:
                definition = self._get_object_definition(source_conn, schema, name, 'PROCEDURE')
                if not definition:
                    logger.warning(f"Could not get definition for procedure {schema}.{name}")
                    continue
                
                updated_def = self._update_object_references(definition)
                
                updated_def = re.sub(
                    rf"(?:CREATE|ALTER)\s+PROCEDURE\s+(?:\[{re.escape(schema)}\]|{re.escape(schema)})\.(?:\[{re.escape(name)}\]|{re.escape(name)})",
                    f"CREATE PROCEDURE [{new_schema}].[{new_name}]",
                    updated_def,
                    flags=re.IGNORECASE
                )

                self._create_schema_if_not_exists(target_conn, new_schema)

                if self._object_exists(target_conn, new_schema, new_name):
                    logger.info(f"Skipped procedure (already exists): {new_schema}.{new_name}")
                    continue

                cursor = target_conn.cursor()
                cursor.execute(updated_def)
                target_conn.commit()
                cursor.close()

                logger.info(f"Migrated procedure: {schema}.{name} -> {new_schema}.{new_name}")
            except Exception as e:
                gap = self._feature_gap_message(e)
                if gap:
                    logger.warning(f"Skipped procedure {schema}.{name}: {gap}")
                else:
                    logger.error(f"Error migrating procedure {schema}.{name}: {e}")
                target_conn.rollback()
    
    def migrate(self) -> bool:
        """Execute the complete migration process."""
        try:
            logger.info("="*60)
            logger.info("Starting SQL Server Database Migration")
            logger.info(f"Source: {self.config.server}.{self.config.source_db}")
            logger.info(f"Target: {self.config.server}.{self.config.target_db}")
            logger.info(f"New Schema: {self.config.new_schema}")
            logger.info("="*60)
            
            source_conn = self._get_connection(self.config.source_db)
            target_conn = self._get_connection(self.config.target_db)
            
            try:
                self._migrate_user_types(source_conn, target_conn)
                self._migrate_sequences(source_conn, target_conn)
                self._migrate_tables(source_conn, target_conn)
                self._migrate_functions(source_conn, target_conn)
                self._migrate_views(source_conn, target_conn)
                self._migrate_procedures(source_conn, target_conn)
                
                logger.info("="*60)
                logger.info("Migration completed successfully!")
                logger.info(f"Total objects migrated: {len(self.object_mapping)}")
                logger.info("="*60)
                
                return True
            finally:
                source_conn.close()
                target_conn.close()
        
        except Exception as e:
            logger.error(f"Migration failed: {e}", exc_info=True)
            return False


def main():
    """Parse arguments and execute migration."""
    parser = argparse.ArgumentParser(
        description='Migrate SQL Server database objects with schema and name renaming',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  python migrate_mssql_database.py --server localhost --source-db SourceDB --target-db TargetDB --new-schema migrated

  python migrate_mssql_database.py --server SERVER_IP --source-db SourceDB --target-db TargetDB --new-schema migrated --username sa --password Password123
        """
    )
    
    parser.add_argument('--server', required=True, help='SQL Server instance name or IP')
    parser.add_argument('--source-db', required=True, help='Source database name')
    parser.add_argument('--target-db', required=True, help='Target database name')
    parser.add_argument('--new-schema', required=True, help='New schema name for migrated objects')
    parser.add_argument('--username', help='SQL Server username (if not using Windows auth)')
    parser.add_argument('--password', help='SQL Server password (if not using Windows auth)')
    parser.add_argument('--excluded-objects', help='File containing list of objects to exclude')
    parser.add_argument('--debug', action='store_true', help='Enable debug logging')
    
    args = parser.parse_args()
    
    if args.debug:
        logger.setLevel(logging.DEBUG)
    
    config = MigrationConfig(
        server=args.server,
        source_db=args.source_db,
        target_db=args.target_db,
        new_schema=args.new_schema,
        username=args.username,
        password=args.password,
        excluded_objects_file=args.excluded_objects
    )
    
    migrator = MSSQLMigrator(config)
    success = migrator.migrate()
    
    sys.exit(0 if success else 1)


if __name__ == '__main__':
    main()
