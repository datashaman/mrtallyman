import pymysql
import os
import slack

from .backup import verified_backup
from .decorators import memoize
from .utilities import get_reward_emojis, team_log
from .slack import get_bot_by_token, post_message
from contextlib import contextmanager
from pymysql.err import ProgrammingError


@contextmanager
def db_cursor():
    db = pymysql.connect(
        host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
        port=int(os.environ.get("MYSQL_PORT", 3306)),
        user=os.environ.get("MYSQL_USER"),
        password=os.environ.get("MYSQL_PASSWORD"),
        db=os.environ.get("MYSQL_DATABASE"),
        autocommit=True,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
    )
    db.show_warnings()

    try:
        yield db.cursor()
    finally:
        db.close()


def get_table_name(suffix):
    return "team_%s" % suffix


@memoize
def get_bot_access_token(team_id):
    team = get_team_config(team_id)

    if team:
        return team["bot_access_token"]


@memoize
def get_bot_id(team_id):
    team = get_team_config(team_id)

    if team and "bot_user_id" in team:
        return team["bot_user_id"]


def create_config_table():
    table_name = get_table_name("config")

    if table_exists(table_name):
        return

    sql = """
    CREATE TABLE `%s` (
        `id` varchar(255) not null,
        `team_name` varchar(255),
        `access_token` varchar(255),
        `bot_access_token` varchar(255),
        `bot_user_id` varchar(255),
        `user_id` varchar(255),
        `golden_threshold` int,
        `golden_emoji` varchar(255) default 'star',
        `reward_emojis` varchar(255),
        `troll_emojis` varchar(255),
        `bonus_emojis` varchar(255) default '',
        `reset_interval` varchar(255),
        `daily_quota` int,
        primary key (`id`)
    );""" % get_table_name("config")

    with db_cursor() as cursor:
        cursor.execute(sql)


def create_team_table(team_id, channel=None):
    table_name = get_table_name(team_id)

    if table_exists(table_name):
        return

    team_log(team_id, "Creating table %s" % table_name, channel)

    sql = """
    CREATE TABLE `%s` (
        `id` int auto_increment,
        `team_id` varchar(255) not null,
        `user_id` varchar(255) not null,
        `rewards_given` int default 0 not null,
        `rewards_given_today` int default 0 not null,
        `rewards_received` int default 0 not null,
        `golden_received` int default 0 not null,
        `trolls_given` int default 0 not null,
        `bonuses_given` int default 0 not null,
        `trolls_given_today` int default 0 not null,
        `bonuses_given_today` int default 0 not null,
        `trolls_received` int default 0 not null,
        `bonuses_received` int default 0 not null,
        primary key (`id`),
        unique key (`team_id`, `user_id`),
        foreign key (`team_id`) references `team_config`(`id`)
    );""" % table_name

    with db_cursor() as cursor:
        cursor.execute(sql)

    team_log(team_id, "Table %s created" % table_name, channel)


def get_team_config(team_id):
    sql = "SELECT * FROM `team_config` WHERE `id` = %s"

    with db_cursor() as cursor:
        cursor.execute(sql, (team_id,))
        return cursor.fetchone()


def get_team_user(team_id, user_id):
    sql = "SELECT * FROM `%s`" % get_table_name(team_id) + " WHERE `user_id` = %s"

    with db_cursor() as cursor:
        cursor.execute(sql, (user_id,))
        return cursor.fetchone()


def get_team_users(team_id):
    sql = "SELECT * FROM `%s`" % get_table_name(team_id)

    with db_cursor() as cursor:
        cursor.execute(sql)
        return cursor.fetchall()


def get_teams_info():
    info = []

    with db_cursor() as cursor:
        sql = "SELECT * FROM `%s` ORDER BY `team_name`" % get_table_name("config")
        cursor.execute(sql)
        teams = cursor.fetchall()

        for team in teams:
            with db_cursor() as users_cursor:
                sql = "SELECT COUNT(*) AS `user_count` FROM `%s`" % get_table_name(
                    team["id"]
                )
                users_cursor.execute(sql)
                result = users_cursor.fetchone()
                info.append({"team": team, "user_count": result["user_count"]})

    return info


def update_team_user(
    team_id, user_id, attribute, value, giver=None, emoji=None, source=None
):
    team = get_team_config(team_id)
    table = get_table_name(team_id)
    threshold = team["golden_threshold"] or 0
    earned = 0

    with db_cursor() as cursor:
        # Serialize concurrent reactions until both balances have been saved.
        cursor.connection.begin()
        cursor.execute(
            f"INSERT INTO `{table}` (team_id, user_id) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE id = id",
            (team_id, user_id),
        )
        cursor.execute(
            f"SELECT * FROM `{table}` WHERE team_id = %s AND user_id = %s FOR UPDATE",
            (team_id, user_id),
        )
        user = cursor.fetchone()
        user[attribute] = max(0, user[attribute] + value)
        if attribute == "rewards_received" and value > 0 and threshold > 0:
            earned, user[attribute] = divmod(user[attribute], threshold)
            user["golden_received"] += earned

        cursor.execute(
            f"UPDATE `{table}` SET `{attribute}` = %s, golden_received = %s WHERE id = %s",
            (user[attribute], user["golden_received"], user["id"]),
        )
        cursor.connection.commit()

    if giver and value > 0:
        emoji = emoji or get_reward_emojis(team)[0]
        notification = "You received a :%s: from <@%s>!" % (emoji, giver)
        if source:
            notification += "\n" + source
        post_message(team_id, notification, user_id)

    if earned:
        post_message(
            team_id,
            "You have earned %d :%s:! Your :%s: have been reset to %d."
            % (
                earned,
                team["golden_emoji"],
                get_reward_emojis(team)[0],
                user[attribute],
            ),
            user_id,
        )

    return user


def create_team_user(team_id, user_id, **attrs):
    user = {
        "golden_received": 0,
        "rewards_given": 0,
        "rewards_given_today": 0,
        "rewards_received": 0,
        "team_id": team_id,
        "trolls_given": 0,
        "bonuses_given": 0,
        "trolls_given_today": 0,
        "bonuses_given_today": 0,
        "trolls_received": 0,
        "bonuses_received": 0,
        "user_id": user_id,
    }
    user.update(attrs)

    sql = (
        "INSERT INTO `%s`" % get_table_name(team_id)
        + " (`team_id`, `user_id`, `rewards_given`, `rewards_given_today`, `golden_received`, `rewards_received`, `trolls_given`, `bonuses_given`, `trolls_given_today`, `bonuses_given_today`, `trolls_received`, `bonuses_received`) values (%(team_id)s, %(user_id)s, %(rewards_given)s, %(rewards_given_today)s, %(golden_received)s, %(rewards_received)s, %(trolls_given)s, %(bonuses_given)s, %(trolls_given_today)s, %(bonuses_given_today)s, %(trolls_received)s, %(bonuses_received)s)"
    )

    with db_cursor() as cursor:
        cursor.execute(sql, user)

    return user


def delete_team_user(team_id, user_id):
    sql = "DELETE FROM `%s`" % get_table_name(team_id) + " WHERE `user_id` = %s"

    with db_cursor() as cursor:
        cursor.execute(sql, (user_id,))


def update_team_config(team_id, **attrs):
    team = get_team_config(team_id)
    table_name = get_table_name("config")

    if team:
        sql = (
            "UPDATE `%s` SET " % table_name
            + ", ".join([f"`{key}` = %({key})s" for key in attrs.keys()])
            + " WHERE `id` = %(id)s"
        )
        args = attrs
        args["id"] = team_id
    else:
        sql = (
            "INSERT INTO `%s`" % table_name
            + " (id, team_name, access_token, bot_access_token, bot_user_id, golden_threshold, golden_emoji, reward_emojis, troll_emojis, bonus_emojis, reset_interval, daily_quota, user_id) values (%(id)s, %(team_name)s, %(access_token)s, %(bot_access_token)s, %(bot_user_id)s, %(golden_threshold)s, %(golden_emoji)s, %(reward_emojis)s, %(troll_emojis)s, %(bonus_emojis)s, %(reset_interval)s, %(daily_quota)s, %(user_id)s)"
        )
        team = {
            "access_token": "",
            "bot_access_token": "",
            "bot_user_id": "",
            "daily_quota": None,
            "bonus_emojis": "",
            "golden_emoji": "star",
            "golden_threshold": None,
            "id": team_id,
            "reset_interval": "never",
            "reward_emojis": "banana",
            "team_name": "",
            "troll_emojis": "troll,trollface",
            "user_id": "",
        }
        args = team
        args.update(attrs)

    with db_cursor() as cursor:
        cursor.execute(sql, args)

    team.update(attrs)

    return team


def table_exists(table_name):
    sql = "SELECT 1 FROM `%s` LIMIT 1" % table_name
    try:
        with db_cursor() as cursor:
            cursor.execute(sql)
        return True
    except ProgrammingError as exc:
        if exc.args[0] == 1146:
            return False
        raise exc


def delete_team_table(team_id, channel):
    table_name = get_table_name(team_id)

    if not table_exists(table_name):
        team_log(team_id, "Table %s is not there" % table_name, channel)
        return

    sql = "DROP TABLE `%s`" % table_name

    with db_cursor() as cursor:
        cursor.execute(sql)

    team_log(team_id, "Table %s deleted" % table_name, channel)


def migrate_golden_rewards(always_backup=False):
    changes = []
    with db_cursor() as cursor:
        cursor.execute("SHOW COLUMNS FROM team_config")
        columns = {row["Field"] for row in cursor.fetchall()}
        if "golden_threshold" not in columns:
            changes.append("ALTER TABLE team_config ADD golden_threshold INT")
        if "golden_emoji" not in columns:
            changes.append(
                "ALTER TABLE team_config ADD golden_emoji VARCHAR(255) DEFAULT 'star'"
            )

        if "bonus_emojis" not in columns:
            changes.append(
                "ALTER TABLE team_config ADD bonus_emojis VARCHAR(255) DEFAULT ''"
            )

        cursor.execute("""
            SELECT col.table_name AS name, col.column_name AS field
            FROM information_schema.columns col
            JOIN team_config c ON col.table_name = CONCAT('team_', c.id)
            WHERE col.table_schema = DATABASE()
        """)
        tables = {}
        for row in cursor.fetchall():
            tables.setdefault(row["name"], set()).add(row["field"])
        counters = {
            "golden_received",
            "bonuses_given",
            "bonuses_given_today",
            "bonuses_received",
        }
        for name, fields in tables.items():
            table = name.replace("`", "``")
            for field in sorted(counters - fields):
                changes.append(
                    f"ALTER TABLE `{table}` ADD `{field}` INT NOT NULL DEFAULT 0"
                )

        if changes or always_backup:
            verified_backup(cursor)
        if changes:
            cursor.execute("SET SESSION lock_wait_timeout = 30")
        for sql in changes:
            try:
                cursor.execute(sql)
            except pymysql.MySQLError as exc:
                # Another worker may have added the column during startup.
                if exc.args[0] != 1060:
                    raise


def init_db(app):
    create_config_table()
    migrate_golden_rewards()

    token = os.environ["SLACK_API_TOKEN"]
    client = slack.WebClient(token=token)
    response = client.auth_test()
    if not response["ok"]:
        abort(400)
    create_team_table(response["team_id"])
    update_team_config(
        response["team_id"],
        team_name=response["team"],
        bot_access_token=token,
        bot_user_id=response["user_id"],
    )


def approved_reset(team_id, interval):
    approvals = os.environ.get("APPROVED_SCORE_RESETS", "").split()
    return (
        interval in ("daily", "weekly", "monthly", "quarterly", "yearly")
        and f"{team_id}:{interval}" in approvals
    )


def reset_all_team_scores(reset_interval):
    with db_cursor() as cursor:
        sql = "SELECT `id` FROM `team_config` WHERE `reset_interval` = %s"
        cursor.execute(sql, (reset_interval,))
        teams = cursor.fetchall()
        team_ids = [team["id"] for team in teams]

    for team_id in team_ids:
        if approved_reset(team_id, reset_interval):
            reset_team_scores(team_id)
        else:
            print(f"Scheduled reset {team_id}:{reset_interval} is paused")


def reset_team_scores(team_id):
    with db_cursor() as cursor:
        sql = """
        UPDATE `%s`
        SET rewards_given = 0,
            rewards_given_today = 0,
            rewards_received = 0,
            trolls_given = 0,
            trolls_given_today = 0,
            trolls_received = 0,
            bonuses_given = 0,
            bonuses_given_today = 0,
            bonuses_received = 0
        """ % get_table_name(team_id)
        cursor.execute(sql)


def reset_team_quotas():
    with db_cursor() as cursor:
        sql = "SELECT `id` FROM `team_config`"
        cursor.execute(sql)
        teams = cursor.fetchall()

        for team in teams:
            sql = """
            UPDATE `%s`
            SET rewards_given_today = 0,
                trolls_given_today = 0,
                bonuses_given_today = 0
            """ % get_table_name(team["id"])
            cursor.execute(sql)
