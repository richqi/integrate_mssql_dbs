"""
Unit tests for SQL Server Database Migration Tool
"""

import unittest
from unittest.mock import Mock, patch, MagicMock
from migrate_mssql_database import MSSQLMigrator, MigrationConfig


class TestMigrationConfig(unittest.TestCase):
    """Test MigrationConfig dataclass."""
    
    def test_config_creation_basic(self):
        """Test basic config creation."""
        config = MigrationConfig(
            server='localhost',
            source_db='SourceDB',
            target_db='TargetDB',
            new_schema='migrated'
        )
        self.assertEqual(config.server, 'localhost')
        self.assertEqual(config.source_db, 'SourceDB')
        self.assertEqual(config.target_db, 'TargetDB')
        self.assertEqual(config.new_schema, 'migrated')
        self.assertIsNone(config.username)
        self.assertIsNone(config.password)


class TestMSSQLMigrator(unittest.TestCase):
    """Test MSSQLMigrator class."""
    
    def setUp(self):
        """Set up test fixtures."""
        self.config = MigrationConfig(
            server='localhost',
            source_db='SourceDB',
            target_db='TargetDB',
            new_schema='migrated'
        )
        self.migrator = MSSQLMigrator(self.config)
    
    def test_is_system_object_sys_schema(self):
        """Test system object detection for sys schema."""
        self.assertTrue(self.migrator._is_system_object('sys', 'any_object'))
    
    def test_is_system_object_information_schema(self):
        """Test system object detection for INFORMATION_SCHEMA."""
        self.assertTrue(self.migrator._is_system_object('INFORMATION_SCHEMA', 'TABLES'))
    
    def test_is_system_object_system_prefix(self):
        """Test system object detection for system prefixes."""
        self.assertTrue(self.migrator._is_system_object('dbo', 'sp_helper'))
        self.assertTrue(self.migrator._is_system_object('dbo', 'xp_dynamic'))
    
    def test_is_system_object_user_object(self):
        """Test that user objects are not marked as system."""
        self.assertFalse(self.migrator._is_system_object('dbo', 'MyTable'))
    
    def test_rename_object_dbo_schema(self):
        """Test object renaming for dbo schema."""
        new_schema, new_name = self.migrator._rename_object('dbo', 'Customers')
        self.assertEqual(new_schema, 'migrated')
        self.assertEqual(new_name, 'dbo_Customers')
    
    def test_rename_object_other_schema(self):
        """Test object renaming for non-dbo schema."""
        new_schema, new_name = self.migrator._rename_object('Person', 'Address')
        self.assertEqual(new_schema, 'migrated')
        self.assertEqual(new_name, 'Person_Address')
    
    def test_escape_identifier(self):
        """Test SQL identifier escaping."""
        result = self.migrator._escape_identifier('TableName')
        self.assertEqual(result, '[TableName]')
    
    def test_update_object_references_bracketed(self):
        """Test reference update with bracketed identifiers."""
        self.migrator.object_mapping[('dbo', 'OldTable')] = ('migrated', 'dbo_OldTable')
        definition = 'SELECT * FROM [dbo].[OldTable]'
        result = self.migrator._update_object_references(definition)
        self.assertIn('[migrated].[dbo_OldTable]', result)
    
    def test_update_object_references_unbracketed(self):
        """Test reference update with unbracketed identifiers."""
        self.migrator.object_mapping[('dbo', 'OldTable')] = ('migrated', 'dbo_OldTable')
        definition = 'SELECT * FROM dbo.OldTable'
        result = self.migrator._update_object_references(definition)
        self.assertIn('migrated.dbo_OldTable', result)


class TestConnectionString(unittest.TestCase):
    """Test connection string building."""
    
    def test_connection_string_windows_auth(self):
        """Test Windows authentication connection string."""
        config = MigrationConfig(
            server='localhost',
            source_db='SourceDB',
            target_db='TargetDB',
            new_schema='migrated'
        )
        migrator = MSSQLMigrator(config)
        conn_str = migrator.connection_string
        self.assertIn('Trusted_Connection=yes', conn_str)
        self.assertNotIn('UID=', conn_str)
    
    def test_connection_string_sql_auth(self):
        """Test SQL Server authentication connection string."""
        config = MigrationConfig(
            server='localhost',
            source_db='SourceDB',
            target_db='TargetDB',
            new_schema='migrated',
            username='sa',
            password='TestPass123'
        )
        migrator = MSSQLMigrator(config)
        conn_str = migrator.connection_string
        self.assertIn('UID=sa', conn_str)
        self.assertIn('PWD=TestPass123', conn_str)


if __name__ == '__main__':
    unittest.main()
