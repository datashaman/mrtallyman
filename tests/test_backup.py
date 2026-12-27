import os
import subprocess
import uuid

import pymysql
import pytest

from mrtallyman.backup import verified_backup
from mrtallyman.db import db_cursor, migrate_golden_rewards


@pytest.fixture
def legacy(monkeypatch, tmp_path):
    database = "tally_test_" + uuid.uuid4().hex
    monkeypatch.setenv("HOME", str(tmp_path))
    with db_cursor() as admin:
        admin.execute(f"CREATE DATABASE `{database}`")
        try:
            monkeypatch.setenv("MYSQL_DATABASE", database)
            with db_cursor() as cursor:
                cursor.execute(
                    "CREATE TABLE team_config (id VARCHAR(20) PRIMARY KEY, reset_interval VARCHAR(20))"
                )
                cursor.execute("INSERT INTO team_config VALUES ('TEST', 'weekly')")
                cursor.execute(
                    "CREATE TABLE team_TEST (id INT PRIMARY KEY, rewards_received INT)"
                )
                cursor.execute("INSERT INTO team_TEST VALUES (1, 42)")
                yield cursor
        finally:
            admin.execute(f"DROP DATABASE `{database}`")


def test_verified_migration_and_rotation(legacy, tmp_path):
    with db_cursor() as cursor:
        old = verified_backup(cursor)
    assert old.stat().st_mode & 0o777 == 0o600
    assert "INSERT INTO `team_TEST` VALUES (1,42)" in old.read_text()
    os.utime(old, (0, 0))
    migrate_golden_rewards()
    assert not old.exists()
    backups = list(tmp_path.rglob("*.sql"))
    assert len(backups) == 1
    assert "golden_received" not in backups[0].read_text()
    migrate_golden_rewards()
    assert list(tmp_path.rglob("*.sql")) == backups
    legacy.execute("SELECT * FROM team_TEST")
    row = legacy.fetchone()
    assert row["rewards_received"] == 42 and row["golden_received"] == 0
    legacy.execute("SELECT reset_interval FROM team_config")
    assert legacy.fetchone()["reset_interval"] == "weekly"


@pytest.mark.parametrize("failure", ["dump", "restore", "mismatch"])
def test_failed_backup_blocks_migration(legacy, monkeypatch, tmp_path, failure):
    with db_cursor() as cursor:
        previous = verified_backup(cursor)
    os.utime(previous, (0, 0))
    run = subprocess.run

    def fail(command, **kwargs):
        if (failure == "dump" and command[0] == "mysqldump") or (
            failure == "restore" and command[0] == "mysql"
        ):
            raise subprocess.CalledProcessError(1, command)
        if failure == "mismatch" and command[0] == "mysql":
            return
        return run(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises((subprocess.CalledProcessError, RuntimeError)):
        migrate_golden_rewards()
    legacy.execute("SHOW COLUMNS FROM team_config LIKE 'golden_threshold'")
    assert not legacy.fetchone()
    assert list(tmp_path.rglob("*.sql")) == [previous]
    legacy.execute(
        "SELECT SCHEMA_NAME FROM information_schema.schemata WHERE SCHEMA_NAME=%s",
        (os.environ["MYSQL_DATABASE"] + "_restore_check",),
    )
    assert not legacy.fetchone()


def test_existing_restore_database_is_preserved(legacy):
    scratch = os.environ["MYSQL_DATABASE"] + "_restore_check"
    legacy.execute(f"CREATE DATABASE `{scratch}`")
    try:
        legacy.execute(f"CREATE TABLE `{scratch}`.sentinel (id INT)")
        with pytest.raises(pymysql.MySQLError) as error:
            verified_backup(legacy)
        assert error.value.args[0] == 1007
        legacy.execute(f"SELECT * FROM `{scratch}`.sentinel")
    finally:
        legacy.execute(f"DROP DATABASE `{scratch}`")
