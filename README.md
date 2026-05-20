# SQL Server Database Migration Tool

A Python utility for migrating database objects (tables, views, functions, stored procedures) from one SQL Server database to another, with automatic schema and object renaming.

## Features

- Migrates tables, views, functions, and stored procedures
- Automatic schema and object renaming according to configurable patterns
- Excludes SQL Server system objects automatically
- Updates internal object references in function and procedure definitions
- Supports both Windows and SQL Server authentication
- Configurable excluded objects list
- Comprehensive logging

## Schema and Naming Conventions

The tool applies the following renaming patterns:

1. **Tables and Views in dbo schema**
   - dbo.TableName -> [new_schema].dbo_TableName

2. **Objects in other schemas**
   - Person.Address -> [new_schema].Person_Address
   - CustomSchema.MyFunction -> [new_schema].CustomSchema_MyFunction

## Installation

### Prerequisites

- Python 3.7+
- ODBC Driver 17 for SQL Server installed
- Access to both source and target SQL Server instances

### Setup

`ash
pip install -r requirements.txt
`

## Usage

### Basic Usage (Windows Authentication)

`ash
python migrate_mssql_database.py \
    --server localhost \
    --source-db SourceDB \
    --target-db TargetDB \
    --new-schema migrated
`

### SQL Server Authentication

`ash
python migrate_mssql_database.py \
    --server 192.168.1.100 \
    --source-db SourceDB \
    --target-db TargetDB \
    --new-schema migrated \
    --username sa \
    --password YourPassword123
`

### With Excluded Objects List

`ash
python migrate_mssql_database.py \
    --server localhost \
    --source-db SourceDB \
    --target-db TargetDB \
    --new-schema migrated \
    --excluded-objects excluded.txt
`

### Debug Mode

`ash
python migrate_mssql_database.py \
    --server localhost \
    --source-db SourceDB \
    --target-db TargetDB \
    --new-schema migrated \
    --debug
`

## Arguments

- --server (required): SQL Server instance name or IP address
- --source-db (required): Source database name
- --target-db (required): Target database name
- --new-schema (required): Schema name for migrated objects
- --username: SQL Server username (for SQL authentication)
- --password: SQL Server password (for SQL authentication)
- --excluded-objects: Path to file with excluded object names (one per line)
- --debug: Enable debug logging

## Excluded Objects File Format

Create a text file with one object name per line:

`	ext
temp_table
staging_view
test_function
`

## Object Migration Order

The tool migrates objects in this order to respect dependencies:

1. Tables (creates the new schema automatically)
2. Views
3. Functions
4. Stored Procedures

## System Objects Exclusion

The following are automatically excluded:

- Objects in sys schema
- Objects in INFORMATION_SCHEMA
- Objects starting with: sp_, xp_, ms_, dt_

## Error Handling

- Failed object migrations are logged but do not stop the process
- Invalid object definitions are skipped with a warning
- Connection errors are reported immediately
- Transactions are rolled back on errors per object

## Logging

Logs are written to stdout with the following format:

`
YYYY-MM-DD HH:MM:SS - LOG_LEVEL - Message
`

## Example Workflow

1. Ensure target database exists
2. Create an excluded objects file if needed
3. Run the migration script
4. Verify migrated objects in target database
5. Update applications to reference new object names

## Troubleshooting

### Connection Issues
- Verify ODBC driver is installed
- Check SQL Server is accessible
- Ensure credentials are correct

### Missing Object Definitions
- Some objects may not have retrievable definitions
- Check SQL Server permissions
- Review logs for specific errors

### Reference Update Failures
- Complex dynamic SQL may not be updated automatically
- Manual review of procedures/functions recommended
- Adjust definitions as needed

## Dependencies

- pyodbc: Python SQL Server driver

## License

This tool is provided as-is for SQL Server database migration purposes.
