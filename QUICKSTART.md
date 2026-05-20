# Quick Start Guide

## Installation

1. **Install Python dependencies**
`ash
pip install -r requirements.txt
`

2. **Verify ODBC Driver**
Ensure you have ODBC Driver 17 for SQL Server installed:
- Windows: Download from Microsoft website
- Linux: Install via package manager (msodbcsql17)

## Basic Migration (5 minutes)

### Step 1: Verify Prerequisites
`ash
# Test connection to SQL Server
sqlcmd -S localhost -d master -Q "SELECT @@VERSION"
`

### Step 2: Run Migration
`ash
python migrate_mssql_database.py \
    --server localhost \
    --source-db SourceDB \
    --target-db TargetDB \
    --new-schema migrated
`

### Step 3: Verify Results
`sql
-- Check migrated tables
SELECT * FROM migrated.dbo_TableName

-- Check migrated views
SELECT * FROM migrated.dbo_ViewName

-- Check migrated procedures
EXEC migrated.dbo_StoredProcedureName
`

## Advanced Usage

### With Excluded Objects
`ash
python migrate_mssql_database.py \
    --server localhost \
    --source-db SourceDB \
    --target-db TargetDB \
    --new-schema migrated \
    --excluded-objects excluded.txt
`

### SQL Server Authentication
`ash
python migrate_mssql_database.py \
    --server 192.168.1.100 \
    --source-db SourceDB \
    --target-db TargetDB \
    --new-schema migrated \
    --username sa \
    --password YourPassword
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

## Pre-Migration Checklist

- [ ] Target database exists
- [ ] Target database is empty
- [ ] User has CREATE SCHEMA permissions
- [ ] Network access to SQL Server verified
- [ ] Excluded objects list prepared (if needed)
- [ ] Backup of source database taken
- [ ] Backup of target database taken

## Common Issues

### "ODBC Driver 17 for SQL Server" not found
**Solution**: Install ODBC Driver from https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server

### Connection timeout
**Solution**: Check firewall rules and SQL Server is running
`ash
# Test connection
sqlcmd -S server_name -d master
`

### Permission denied creating schema
**Solution**: User needs ALTER DATABASE permission
`sql
-- Grant permissions (as SA)
GRANT ALTER ON DATABASE TargetDB TO [domain\username]
`

### Missing object definitions
**Solution**: Some objects may not be migratable, check logs
`ash
# Run with debug mode to see details
python migrate_mssql_database.py --server localhost --source-db SourceDB --target-db TargetDB --new-schema migrated --debug
`

## Post-Migration Tasks

1. **Verify Schema**
`sql
-- List migrated tables
SELECT TABLE_SCHEMA, TABLE_NAME 
FROM INFORMATION_SCHEMA.TABLES 
WHERE TABLE_SCHEMA = 'migrated'

-- List migrated procedures
SELECT ROUTINE_SCHEMA, ROUTINE_NAME 
FROM INFORMATION_SCHEMA.ROUTINES 
WHERE ROUTINE_SCHEMA = 'migrated'
`

2. **Test Objects**
- Execute procedures with sample data
- Run views to verify correctness
- Check for any broken references

3. **Update Application Code**
- Change object references from old to new schema
- Update connection strings if needed
- Test thoroughly before production

4. **Set Permissions**
`sql
-- Grant necessary permissions to application users
GRANT SELECT, INSERT, UPDATE, DELETE ON SCHEMA::migrated TO [app_user]
GRANT EXECUTE ON SCHEMA::migrated TO [app_user]
`

## Running Tests

`ash
# Run all tests
python -m unittest discover

# Run specific test file
python -m unittest test_migrate

# Run with verbose output
python -m unittest discover -v
`

## Next Steps

1. Read the full documentation in CLAUDE.md
2. Review the README.md for detailed information
3. Examine migrate_mssql_database.py for code structure
4. Check test_migrate.py for usage examples

## Support

For issues or questions:
1. Check the README.md troubleshooting section
2. Enable debug mode to see detailed logs
3. Review SQL Server error logs
4. Check ODBC driver logs
