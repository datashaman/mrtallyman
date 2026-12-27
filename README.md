# mrtallyman

Slack bot that tallies scores for a team. Uses MySQL to store results and multiprocessing.Process to handle long running tasks.

Setup an app and a bot on Slack, deploy the app to a host somewhere. Verify the Request URL and subscribe to the following events:

- `app_mention`
- `message.channels`
- `message.im`
- `reaction_added`
- `reaction_removed`

Grant the following OAuth scopes to the bot:

- `bot`
- `channels:history`
- `im:history`
- `reactions:read`

## Local Development

Installation (production):

    mkvirtualenv -r requirements.txt mrtallyman

Installation (testing and development):

    mkvirtualenv -r requirements-testing.txt mrtallyman

Configuration for development:

    cp .env.example .env

Edit the .env to match your app's details.

Running:

    flask run

## Operations

The bot must be invited to a channel to respond to events.

To reward a user, mention them in a message with a variable number of reward emojis (default :banana:):

    @user1 here have a :banana:
    @user2 @user3 you deserve 2! :banana: :banana:

Mentions such as the above cannot be edited to remove the reward. Once it's posted, it's scored.

Another way to reward a user is to add a :banana: reaction to their messages.

As a public service to all, you can also mark a user as a troll by adding a _troll_ reaction to a message of theirs.

Removing a reaction of :banana: or :troll: will reduce the score of the user appropriately.

A user cannot reward themselves or bot users, either by app mentions or reactions.

To see the leaderboard use one of the following:

    @mrtallyman bananas
    @mrtallyman leaderboard
    @mrtallyman tally

The leaderboard shows the names of the top users who've given and received rewards since the last table reset, as well as the _troll_ scores.

It displays names instead of user mentions to avoid notification fatigue when someone wants to see the leaderboard.

To see your own scores use one of the following:

    @mrtallyman tallyme
    @mrtallyman tally me

All of the above app mentions can also be used in a private channel with the bot (without the bot prefix):

    bananas
    leaderboard
    tally
    tallyme
    tally me

If you are an admin in the workspace or your username is in the comma-separated environment variable _ADMINS_, you can privately message the bot to reset the leaderboards:

    reset!

## Backups and scheduled resets

Run `python -m mrtallyman.maintenance` from the application directory as the
service account to make a verified backup and list active reset intervals.
Add `--migrate` to apply pending schema changes after verification. Deployment
runs this command with `--migrate`. Flask startup also requires a verified
backup before it alters existing tables.

The deployment script installs a daily backup at 23:45 server time in
`/etc/cron.d/mrtallyman-backup`. Check cron mail for failures. If installing
manually, use the account, working directory and Python environment of the
running service. Verify the paths before deploying since the legacy service
and reset cron examples use `marlinf` and the deploy script uses `mrtallyman`.

The host needs MySQL's `mysql` and `mysqldump` clients. Reserve
`<MYSQL_DATABASE>_restore_check` on the same server. The app account needs
permission to create, populate, read and drop that separate database.
Deployment provisions this on local MySQL at port 3306. Provision it separately
for a remote server. Allow space for two dumps and the restored database.
Each run restores the dump, dumps the restored database again and compares
the files. An existing check database blocks verification. Confirm no job
is running and inspect its contents before removing a leftover check database.

Verified dumps are private SQL files under `~/mrtallyman-backups/<MYSQL_DATABASE>/`.
Backups older than 30 days expire only after a successful verification.
They contain Slack credentials. Keep an encrypted copy off the host to protect
against disk loss. To recover, stop writes and scheduled tasks, restore into
a new empty database with `mysql NEW_DATABASE < /path/to/backup.sql`, check
the team settings and scores, then point the app at the recovered database.
Keep the original database until recovery is confirmed.

Scheduled score resets are paused by default. Review the team IDs and intervals
printed by the backup command. To approve specific schedules, set for example
`APPROVED_SCORE_RESETS="T123:monthly T456:weekly"` in the reset job's `.env`.
Changing an interval requires a matching approval. Remove a pair to pause it.
This does not disable admin `reset!` messages or daily quota resets.
