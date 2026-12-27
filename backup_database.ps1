# PrintFlow Express — Online SQLite Database Backup
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

python -c "
from pathlib import Path
from services.cleanup_service import backup_sqlite_db
res = backup_sqlite_db(Path('printflow.db'), Path('backups'), keep_last=14)
print(f'Backup created: backups/{res[\"backup_file\"]} ({res[\"bytes\"]} bytes, pruned {res[\"pruned\"]} old)')
"
