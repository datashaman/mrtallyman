"""Back up MySQL without starting Flask or contacting Slack."""

import argparse

from dotenv import load_dotenv

from .backup import verified_backup
from .db import db_cursor, migrate_golden_rewards, table_exists, approved_reset


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--migrate", action="store_true")
    args = parser.parse_args()
    load_dotenv(".env")
    configured = table_exists("team_config")
    with db_cursor() as cursor:
        if configured:
            cursor.execute(
                "SELECT id, reset_interval FROM team_config WHERE reset_interval <> 'never'"
            )
            for team in cursor.fetchall():
                team_id, interval = team["id"], team["reset_interval"]
                status = "approved" if approved_reset(team_id, interval) else "paused"
                print(f"Scheduled reset {team_id}:{interval} is {status}")
        if args.migrate and configured:
            migrate_golden_rewards(always_backup=True)
        else:
            verified_backup(cursor)


if __name__ == "__main__":
    main()
