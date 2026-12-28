#!/usr/bin/env bash
# Backup diário do SQLite (API online, modo WAL) com retenção de 14 dias.
# Uso: scripts/backup.sh [caminho/do/xau.db]
#   BACKUP_DIR (padrão: pasta do banco), BACKUP_KEEP_DAYS (padrão: 14), PYTHON (opcional, fallback sem sqlite3)
# Restaurar: pare a API e copie data/backup-AAAAMMDD.db para data/xau.db (apague xau.db-wal/-shm antigos).
set -euo pipefail

DB="${1:-data/xau.db}"
DIR="${BACKUP_DIR:-$(dirname "$DB")}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
OUT="$DIR/backup-$(date -u +%Y%m%d).db"

if [ ! -f "$DB" ]; then
  echo "backup: database not found: $DB" >&2
  exit 1
fi
mkdir -p "$DIR"
rm -f "$OUT.tmp"

if command -v sqlite3 >/dev/null 2>&1; then
  sqlite3 "$DB" ".backup '$OUT.tmp'"
  check="$(sqlite3 "$OUT.tmp" 'PRAGMA integrity_check;')"
else
  PY="${PYTHON:-}"
  if [ -z "$PY" ]; then
    for cand in python3 python; do
      if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import sqlite3' >/dev/null 2>&1; then PY="$cand"; break; fi
    done
  fi
  if [ -z "$PY" ]; then
    echo "backup: neither sqlite3 nor python with sqlite3 is available" >&2
    exit 1
  fi
  check="$("$PY" - "$DB" "$OUT.tmp" <<'PYCODE'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
print(dst.execute("PRAGMA integrity_check").fetchone()[0])
dst.close()
src.close()
PYCODE
)"
fi

check="$(printf '%s' "$check" | tr -d '\r')"
if [ "$check" != "ok" ]; then
  echo "backup: integrity check failed: $check" >&2
  rm -f "$OUT.tmp"
  exit 1
fi
mv -f "$OUT.tmp" "$OUT"
echo "backup: wrote $OUT"

# retenção: apaga backups com mais de KEEP_DAYS dias
find "$DIR" -maxdepth 1 -type f -name 'backup-*.db' -mtime +"$((KEEP_DAYS - 1))" -print -delete
