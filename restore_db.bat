@echo off
echo Warning: This will overwrite the current database!
set /p dbname="Enter backup filename (e.g., zashpal_ops_backup_20260328_1641.db): "
copy "backups\%dbname%" zashpal_ops.db
echo Database Restored!
pause