#!/usr/bin/env python3
"""
Project initialization script - sets up the migration tool environment.
"""

import sys
import os
import subprocess
from pathlib import Path


def check_python_version():
    """Verify Python 3.7+ is installed."""
    if sys.version_info < (3, 7):
        print(f"Error: Python 3.7+ required, found {sys.version}")
        return False
    print(f"✓ Python version {sys.version.split()[0]} OK")
    return True


def check_odbc_driver():
    """Check if ODBC driver is installed."""
    try:
        import pyodbc
        drivers = pyodbc.drivers()
        if any('SQL Server' in d for d in drivers):
            print(f"✓ ODBC Driver found")
            return True
    except:
        pass
    
    print("Warning: ODBC Driver 17 for SQL Server not detected")
    print("  Install from: https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server")
    return False


def install_dependencies():
    """Install Python dependencies."""
    requirements_file = Path(__file__).parent / 'requirements.txt'
    if not requirements_file.exists():
        print("Error: requirements.txt not found")
        return False
    
    print("Installing Python dependencies...")
    try:
        subprocess.check_call([sys.executable, '-m', 'pip', 'install', '-r', str(requirements_file)])
        print("✓ Dependencies installed")
        return True
    except subprocess.CalledProcessError:
        print("Error: Failed to install dependencies")
        return False


def verify_structure():
    """Verify project structure."""
    required_files = [
        'migrate_mssql_database.py',
        'requirements.txt',
        'README.md',
        'CLAUDE.md',
        'test_migrate.py'
    ]
    
    project_dir = Path(__file__).parent
    missing = [f for f in required_files if not (project_dir / f).exists()]
    
    if missing:
        print(f"Error: Missing files: {', '.join(missing)}")
        return False
    
    print("✓ Project structure verified")
    return True


def main():
    """Run initialization checks."""
    print("="*60)
    print("SQL Server Migration Tool - Initialization")
    print("="*60)
    
    checks = [
        ("Python version check", check_python_version),
        ("Project structure check", verify_structure),
        ("ODBC driver check", check_odbc_driver),
        ("Dependencies installation", install_dependencies),
    ]
    
    results = []
    for name, check_func in checks:
        print(f"\n{name}...")
        try:
            result = check_func()
            results.append(result)
        except Exception as e:
            print(f"Error: {e}")
            results.append(False)
    
    print("\n" + "="*60)
    if all(results[:-1]):  # All except optional ODBC check
        print("Initialization successful!")
        print("\nNext steps:")
        print("1. Review QUICKSTART.md for usage instructions")
        print("2. Run: python -m unittest discover -v (to verify tests)")
        print("3. Execute migration with: python migrate_mssql_database.py --help")
        return 0
    else:
        print("Initialization failed - check errors above")
        return 1


if __name__ == '__main__':
    sys.exit(main())
