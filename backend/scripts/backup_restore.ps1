[CmdletBinding()]
param(
    [ValidateSet('backup','verify')][string]$Action,
    [string]$Directory = 'D:\smart-ekyc-backups',
    [string]$TemporaryDatabase = 'smart_kyc_restore_check'
)
$ErrorActionPreference = 'Stop'
$started = Get-Date
if ($Directory -notmatch '^D:[\\/]' -or $Directory.StartsWith((Get-Location).Path, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Backup directory must be outside the repository and on D:.'
}
if ($TemporaryDatabase -notmatch '^[a-zA-Z][a-zA-Z0-9_]{0,62}$') {
    throw 'Temporary database name is invalid or reserved.'
}
New-Item -ItemType Directory -Force -Path $Directory | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$dumpPath = Join-Path $Directory "database-$stamp.dump"
$storagePath = Join-Path $Directory "encrypted-storage-$stamp.tar"
$pgId = (docker compose ps -q postgres).Trim()
$apiId = (docker compose ps -q api).Trim()
if (-not $pgId -or -not $apiId) { throw 'Compose postgres and api services must be running.' }
$projectDatabase = (docker exec $pgId sh -c 'printf "%s" "$POSTGRES_DB"').Trim()
if ($TemporaryDatabase -eq $projectDatabase) {
    throw 'Temporary database must not be the project database.'
}
if ($Action -eq 'backup') {
    docker exec $pgId sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/step13-backup.dump'
    if ($LASTEXITCODE -ne 0) { throw 'pg_dump failed.' }
    docker cp "${pgId}:/tmp/step13-backup.dump" $dumpPath | Out-Null
    docker exec $apiId sh -c 'tar -C /var/lib/kyc-documents -cf /tmp/step13-storage.tar .'
    if ($LASTEXITCODE -ne 0) { throw 'Encrypted storage archive failed.' }
    docker cp "${apiId}:/tmp/step13-storage.tar" $storagePath | Out-Null
    docker exec $pgId rm -f /tmp/step13-backup.dump | Out-Null
    docker exec $apiId rm -f /tmp/step13-storage.tar | Out-Null
    if (-not (Test-Path -LiteralPath $dumpPath) -or -not (Test-Path -LiteralPath $storagePath)) { throw 'Backup artifact missing.' }
    'Backup created on D:; artifact contents suppressed.'
    exit 0
}
$dump = Get-ChildItem -LiteralPath $Directory -Filter 'database-*.dump' | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $dump) { throw 'No database dump found in configured backup directory.' }
$exists = docker exec $pgId sh -c "psql -U `"`$POSTGRES_USER`" -d postgres -Atc `"SELECT 1 FROM pg_database WHERE datname='$TemporaryDatabase'`""
if ($exists -match '1') { throw 'Temporary database already exists; refusing to overwrite it.' }
docker exec $pgId sh -c "createdb -U `"`$POSTGRES_USER`" '$TemporaryDatabase'"
if ($LASTEXITCODE -ne 0) { throw 'Temporary database creation failed.' }
docker cp $dump.FullName "${pgId}:/tmp/step13-restore.dump" | Out-Null
docker exec $pgId sh -c "pg_restore --no-owner -U `"`$POSTGRES_USER`" -d '$TemporaryDatabase' /tmp/step13-restore.dump"
if ($LASTEXITCODE -ne 0) { throw 'Temporary restore failed.' }
$countCheck = @"
import asyncio, logging, os
logging.disable(logging.CRITICAL)
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from app.core.config import get_settings
async def counts(engine):
    async with engine.connect() as connection:
        row = await connection.execute(text('SELECT (SELECT count(*) FROM banks),(SELECT count(*) FROM verification_cases),(SELECT count(*) FROM decisions),(SELECT count(*) FROM audit_logs),(SELECT count(*) FROM audit_outbox)'))
        return tuple(row.one())
async def main():
    settings = get_settings()
    source = create_async_engine(settings.database_url)
    restored = create_async_engine(make_url(settings.database_url).set(database=os.environ['RESTORE_DB']))
    try:
        left, right = await counts(source), await counts(restored)
        if left[:3] != right[:3] or left[3] + left[4] != right[3] + right[4]: raise SystemExit('restored business or total audit counts differ')
        print('counts=' + '|'.join(str(value) for value in left))
    finally:
        await source.dispose(); await restored.dispose()
asyncio.run(main())
"@
$countOutput = $countCheck | docker exec -i -e "RESTORE_DB=$TemporaryDatabase" $apiId python -
if ($LASTEXITCODE -ne 0) { throw 'Table count comparison failed.' }
$countLine = $countOutput | Where-Object { $_ -match '^counts=\d+\|\d+\|\d+\|\d+\|\d+$' } | Select-Object -Last 1
if (-not $countLine) { throw 'Table count output was invalid.' }
$counts = $countLine.Substring(7).Split('|')
$check = @"
import asyncio, os
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.engine import make_url
from app.core.config import get_settings
from app.modules.audit.service import verify_chain
async def main():
    settings = get_settings()
    engine = create_async_engine(make_url(settings.database_url).set(database=os.environ['RESTORE_DB']))
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        result = await verify_chain(session)
        print(f'audit_chain_valid={str(result.valid).lower()} entries={result.entries_checked}')
        if not result.valid: raise SystemExit(1)
    await engine.dispose()
asyncio.run(main())
"@
$check | docker exec -i -e "RESTORE_DB=$TemporaryDatabase" $apiId python -
if ($LASTEXITCODE -ne 0) { throw 'Restored audit chain verification failed.' }
'database counts match; restored audit chain verified.'
"row_counts banks=$($counts[0]) cases=$($counts[1]) decisions=$($counts[2]) audit_logs=$($counts[3]) audit_outbox=$($counts[4])"
"restore_elapsed_seconds=$([math]::Round(((Get-Date) - $started).TotalSeconds, 2))"
docker exec $pgId rm -f /tmp/step13-restore.dump | Out-Null
docker exec $pgId sh -c "dropdb -U `"`$POSTGRES_USER`" '$TemporaryDatabase'"
if ($LASTEXITCODE -ne 0) { throw 'Temporary database cleanup failed.' }
'Only the created temporary restore database was dropped.'
