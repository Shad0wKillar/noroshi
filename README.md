# Noroshi

Get an email when a scheduled job fails or its log goes quiet. Noroshi is a Python CLI for scripts you already run. It keeps job state and pending alerts in SQLite and sends mail over SMTP with STARTTLS.

| Job type | How it works | When it alerts |
| --- | --- | --- |
| **Log** | Your scheduler runs the script. The monitor reads new lines from its log. | A line matches the failure pattern, the log becomes unreadable, or a configured silence limit expires. |
| **Command** | Your scheduler calls the monitor to run an executable with its arguments. | The command exits unsuccessfully, exceeds its timeout, or fails to start. |

## Install

From the repository directory, with Python 3.9 or later:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt .
. .venv/bin/activate
noroshi list
```

The monitor uses only the Python standard library at runtime. The shell and cron examples below assume a Unix-like system.

## Try it with a log

This example uses a temporary registry so you can see a job change state before setting up email. Run it in the activated environment.

```sh
(
  demo=$(mktemp -d)
  export KA_DB="$demo/jobs.sqlite3"
  touch "$demo/worker.log"
  noroshi attach-log worker "$demo/worker.log" --stale-after 900
  echo '2026-01-15T12:00:00Z OK finished' >> "$demo/worker.log"
  noroshi check
  noroshi list
)
```

You should see `worker` with state `ok` and zero queued alerts. A newly attached log starts at `unknown` until the monitor reads its first result. It starts reading at the current end of the file, so old failures don't trigger new alerts.

## Enable email

Copy the [settings template](.env.example) to a private file. Skip the copy if you already have a settings file.

```sh
mkdir -p "$HOME/.config/noroshi"
install -m 600 .env.example "$HOME/.config/noroshi/mail.env"
```

Set `KA_SMTP_USER` to your Gmail address, `KA_SMTP_PASSWORD` to your app password, and `KA_TO` to the recipient. Existing files can also use `Sender`, `SMTP`, and `Receiver`, respectively. The monitor reads environment variables. Load the settings into your shell before testing:

```sh
set -a
. "$HOME/.config/noroshi/mail.env"
set +a
noroshi test-email
```

Check the recipient's inbox. To use another provider, set `KA_SMTP_HOST` and `KA_SMTP_PORT`. The defaults are `smtp.gmail.com` and `587`. For a STARTTLS relay that accepts unauthenticated mail, omit the login and password and set `KA_FROM` to the sender.

## Attach your jobs

**Existing logs.** Leave the script's schedule in place. By default the monitor recognizes a leading timestamp or other single token followed by `OK`, `FAIL`, or `ERROR`. For several jobs with the same directory layout, one loop handles registration:

```sh
for job in resnet18-crnn-ocr chefgenie huggy; do
  noroshi attach-log "$job" "$HOME/hf-keepalive/$job/keepalive.log" --stale-after 14400
done
```

Replace the names and paths with your own. The logs must already exist. The four-hour silence limit in this example suits jobs that can go three hours between results. Set it above the longest normal gap, or omit it to monitor explicit failures only. For another log format, supply Python regular expressions:

```sh
noroshi attach-log worker "$HOME/jobs/worker.log" --failure '^DOWN\b' --success '^UP\b'
```

**Executable commands.** Register the executable once, then call `run` each time the job should execute. This example assumes an existing executable script at the indicated path:

```sh
noroshi attach-command --timeout 90 --cwd "$HOME/jobs" cloud-ping -- "$HOME/jobs/cloud-ping.sh"
noroshi run cloud-ping
```

For a Python script, pass its virtual environment's Python executable followed by the script path. The registry stores command arguments, so pass credentials through the job's environment. If cron already runs the command, replace that invocation with the wrapped one to avoid running it twice.

## Schedule checks

At your shell prompt, run:

```sh
crontab -e
```

In the editor that opens, add the line below. Adjust the installation path, then save and exit. Pasting the five stars at a zsh prompt expands them to filenames, which can produce `command not found: README.md`. Use the same account for setup and cron. Each minute, `check` reads the logs and delivers pending alerts for both job types.

```cron
* * * * * set -a && . "$HOME/.config/noroshi/mail.env" && "$HOME/noroshi/.venv/bin/noroshi" check
```

Run `crontab -l` at the shell prompt to confirm the entry was saved. For a one-time check from the shell, load the email settings as described above and run `noroshi check`.

Command jobs also need their own schedule. For example:

```cron
*/10 * * * * "$HOME/noroshi/.venv/bin/noroshi" run cloud-ping
```

## Inspect or detach

```sh
noroshi list
noroshi detach cloud-ping
```

Detaching removes the registration and its queued alerts. Remove any corresponding scheduled `run` command yourself. An email already in flight may still arrive. By default the registry lives at `~/.noroshi/jobs.sqlite3`. Existing installations continue using `~/.keepalive-monitor/jobs.sqlite3` if the new path is absent. To choose another database, set `KA_DB` or pass `--db PATH` before the subcommand.

## Operational details

- A job entering a failed state queues one email. Repeated failures belong to that incident until a success is observed.
- If SMTP delivery fails, `check` exits unsuccessfully and retains the alert for the next check. A crash after SMTP acceptance can cause a duplicate.
- Each check reads up to 1 MiB per log and processes complete lines. Keep individual lines below that limit. Rotation or truncation between checks can discard unread lines.
- Silence detection depends on the monitor host and scheduler continuing to run. A command that never gets invoked generates no exit status. A log with a silence limit can cover that case.

## Tests

```sh
.venv/bin/python -m unittest discover -s tests -v
```

The suite exercises log parsing, timeouts, missing executables, persistent alerts, and SMTP delivery. The SMTP test uses a local server and the OpenSSL CLI to generate a temporary certificate. It requires no external account.
