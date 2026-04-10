@echo off
echo Backing up ZASHPAL SQLite Database...
set datetime=%date:~-4,4%%date:~-10,2%%date:~-7,2%_%time:~0,2%%time:~3,2%
set datetime=%datetime: =0%
copy zashpal_ops.db "backups\zashpal_ops_backup_%datetime%.db"
echo Backup Complete!
pause