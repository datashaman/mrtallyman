import filecmp
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path


def verified_backup(cursor):
    database = os.environ["MYSQL_DATABASE"]
    if not re.fullmatch(r"[A-Za-z0-9_]{1,50}", database):
        raise ValueError(
            "Expected a database name of 1-50 letters, digits or underscores"
        )
    scratch = database + "_restore_check"
    # Hold through migration until db_cursor closes, so workers cannot share the scratch DB.
    cursor.execute("SELECT GET_LOCK(%s, 60) AS acquired", (scratch,))
    if cursor.fetchone()["acquired"] != 1:
        raise RuntimeError("Another database backup is still running")
    directory = Path.home() / "mrtallyman-backups" / database
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    connection = [
        "--no-defaults",
        "--protocol=TCP",
        "--host=" + os.environ.get("MYSQL_HOST", "127.0.0.1"),
        "--port=" + os.environ.get("MYSQL_PORT", "3306"),
        "--user=" + os.environ["MYSQL_USER"],
        "--default-character-set=utf8mb4",
    ]
    env = {
        "PATH": os.environ["PATH"],
        "MYSQL_PWD": os.environ.get("MYSQL_PASSWORD", ""),
    }
    dump = [
        "mysqldump",
        *connection,
        "--single-transaction",
        "--no-tablespaces",
        "--loose-skip-masking-policies",
        "--set-gtid-purged=OFF",
        "--skip-comments",
        "--order-by-primary",
        "--skip-add-drop-table",
    ]
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        original = Path(tmp) / "backup.sql"
        restored = Path(tmp) / "restored.sql"
        with original.open("xb") as output:
            subprocess.run([*dump, database], stdout=output, env=env, check=True)
            os.fsync(output.fileno())
        original.chmod(0o600)
        if not original.stat().st_size:
            raise RuntimeError("Empty MySQL dump")
        # Never reuse or drop a database we didn't create.
        cursor.execute(f"CREATE DATABASE `{scratch}`")
        try:
            with original.open("rb") as source:
                subprocess.run(
                    [
                        "mysql",
                        *connection,
                        "--binary-mode",
                        "--local-infile=0",
                        scratch,
                    ],
                    stdin=source,
                    env=env,
                    check=True,
                )
            with restored.open("xb") as output:
                subprocess.run([*dump, scratch], stdout=output, env=env, check=True)
            if not filecmp.cmp(original, restored, shallow=False):
                raise RuntimeError("Restored database differs from the backup")
        finally:
            cursor.execute(f"DROP DATABASE `{scratch}`")

        target = directory / f"backup-{time.time_ns()}.sql"
        original.rename(target)
        print(f"Verified MySQL backup {target}", flush=True)

    cutoff = time.time() - 30 * 86400
    for path in directory.glob("backup-*.sql"):
        if (
            re.fullmatch(r"backup-[0-9]+\.sql", path.name)
            and path.stat().st_mtime < cutoff
        ):
            path.unlink()
    return target
