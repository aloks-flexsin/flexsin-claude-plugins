# Task 49 — Always-on watcher on native Windows

## Intent
On native Windows, the watcher must keep running after the Claude session ends and come back after a crash, as it
already does on Linux (systemd) and macOS (launchd). For: Windows users of unattended runs. Success:
`autoservice.py install --apply` on Windows registers a Task Scheduler task that starts the watcher at sign-in and
restarts it after a failure (not after a clean stop or exit 2); `status` and `remove` work. Out of scope: running while
signed out, a sandbox on Windows.

## Context
`auto-runner/bin/autoservice.py` supports only Linux and macOS (`kind_for` returns None on Windows; "use WSL").
`commands/setup.md` step 6 says "On Windows say that WSL is needed". The watcher died with the session on the Windows
project.

## Key decisions
- **Task Scheduler via an XML definition** (`schtasks /Create /TN <name> /XML <file> /F`): no extra software, per-user,
  starts at logon (`LogonTrigger` for the current user), `MultipleInstancesPolicy` IgnoreNew, no time limit
  (`ExecutionTimeLimit` PT0S), runs only when signed in (`InteractiveToken`), so no password is stored.
- **Restart policy in Python, not Task Scheduler.** Task Scheduler's own restart-on-failure does not reliably fire on a
  non-zero exit. The task runs `python autoservice.py run --project DIR`, a small supervisor loop (`keep_running`) that
  starts `autowatch.py`, appends its output to `.auto/run/watch-service.log`, stops on exit 0 or 2, and otherwise waits
  60 s and starts it again, at most 5 starts in 10 minutes (the same policy as the systemd unit). Testable with fakes.
- **Environment:** a scheduled task inherits the user's environment variables, so `AUTO_RUNNER_USER`/`ACCOUNT` set with
  `[Environment]::SetEnvironmentVariable(..., 'User')` are seen; the XML holds no variables and never a token.
- XML file kept at `%LOCALAPPDATA%\auto-runner\<name>.xml` with the `MARK` comment, so `install` keeps its
  never-overwrite-a-foreign-file rule and `status` can compare it.

## Slices
- **Slice 1 The watcher survives the session on Windows.** After it, a Windows user installs the service from setup and
  the watcher runs at sign-in and after a crash.

## Journeys
None (OS integration); tests with fake runners prove it. A real Windows check is under Needs a person.

## Reuse check
| Requirement | Options | Cost | Licence | Recommendation |
|---|---|---|---|---|
| Start a program at sign-in and keep it running on Windows | Task Scheduler (built in, `schtasks`); NSSM (https://nssm.cc, unverified); WinSW (https://github.com/winsw/winsw, unverified) | free | built in / public domain / MIT | Reuse Task Scheduler: built in, per-user, no install or admin rights |

## Needs a person
- Run `autoservice.py install --apply` on a real Windows machine, sign out and in, and kill the watcher once to see it
  restart (this container is Linux).

## Execution (local only)
As before: `--enqueue windows-watch-service --allow-dirty --max-iterations 3`, review, remove the worktree.

## Queue items
- [ ] **AA1 A restart loop the Windows task can run.** In `auto-runner/bin/autoservice.py`, add `keep_running(project, python=None, spawn=None, sleep=None, clock=None)`: starts `[python, WATCH_SCRIPT, '--project', project]` through `spawn(argv, log_path) -> exit code` (default: `subprocess.run` with stdout and stderr appended to `project/.auto/run/watch-service.log`), returns on exit 0 or `NOT_STARTED_EXIT`, otherwise calls `sleep(RESTART_SEC)` and starts again, giving up (returns the last code, with a log line) after 5 starts within 600 seconds by `clock`. Add the subcommand `run` to `main()` (`autoservice.py run --project DIR`), handled before `plan()` is called (it needs no service plan; add 'run' to the argparse choices, and give `main` keyword parameters `spawn=None, sleep=None, clock=None` passed to `keep_running`), that calls it and exits with its code. On Windows the default `spawn` passes `creationflags=subprocess.CREATE_NO_WINDOW` so the watcher opens no console window. Update `auto-runner/README.md`.
  *Slice:* 1 The watcher survives the session on Windows
  *Kind:* feature
  *Acceptance:* `python -m pytest -q tests/auto_runner/test_autoservice.py` passes, including new tests with a fake `spawn`, `sleep` and `clock`: exit 0 stops after one start; exit 2 stops after one start; exits 1,1,0 start three times and sleep twice with 60; six failures inside 600 s stop after the fifth start; failures spread over more than 600 s keep restarting; `main(['run', '--project', p], platform='win32', ...)` calls the fake `spawn` and does not return 2.
- [ ] **AA2 Install, check and remove the watcher as a Windows scheduled task.** In `auto-runner/bin/autoservice.py`, make `kind_for('win32')` return `'schtasks'`; `service_path` for it is `<home>/AppData/Local/auto-runner/<name>.xml`; add `render_schtasks(project, python)` returning Task Scheduler XML (UTF-16 not required; write UTF-8 with `encoding="UTF-8"` in the declaration) that holds the `MARK` in a comment, a `LogonTrigger` for the current user (`<UserId>` in the trigger and the Principal is `env['USERDOMAIN'] + '\\' + env['USERNAME']`, or `USERNAME` alone when `USERDOMAIN` is missing; `render_schtasks` takes `env`), `InteractiveToken`, `MultipleInstancesPolicy` IgnoreNew, `ExecutionTimeLimit` PT0S, `DisallowStartIfOnBatteries` false, and one `Exec` action running `pythonw.exe` from the same folder as the Python in use when it exists (no console window), else that Python, with arguments `"<autoservice.py>" run --project "<project>"` and `WorkingDirectory` the project. In `plan()`: start = `[['schtasks', '/Create', '/TN', name, '/XML', str(path), '/F'], ['schtasks', '/Run', '/TN', name]]`, stop = `[['schtasks', '/End', '/TN', name], ['schtasks', '/Delete', '/TN', name, '/F']]`. `status()` for it runs `['schtasks', '/Query', '/TN', name, '/FO', 'LIST']` and reports running when the output has a `Status:` line saying `Running`. `remove()` ignores a failing `/End` (task not running). `describe()` says it starts at sign-in and only while signed in. The unsupported-platform `ServiceError` text (in `service_path` and `plan`) becomes 'no service definition for this operating system'; move `test_windows_is_refused_with_a_reason` and the `win32` case of `test_cli_previews_without_apply_and_exit_codes` to the platform `'sunos5'`. Update the module docstring, `auto-runner/commands/setup.md` step 6 (offer it on Windows too, no WSL needed for the watcher), and `auto-runner/README.md`.
  *Slice:* 1 The watcher survives the session on Windows
  *Kind:* feature
  *Acceptance:* `python -m pytest -q tests/auto_runner/test_autoservice.py` passes, including new tests with `platform='win32'`, a temp `home` and a fake runner: the plan's path ends in `AppData/Local/auto-runner/<name>.xml`; the XML parses with `xml.etree.ElementTree`, has the `LogonTrigger` with `<UserId>` `DOM\\me` from a fake env (`USERDOMAIN=DOM`, `USERNAME=me`), `IgnoreNew`, `PT0S` and an action whose arguments contain `run --project`; `install` writes the file and runs `/Create` then `/Run`; `status` reports running from a fake `Status:                               Running` output and not running otherwise; `remove` runs `/End` and `/Delete` and deletes the file even when `/End` fails; a foreign file at the path is not overwritten; with a temp folder holding a fake `python.exe` and `pythonw.exe`, the action uses `pythonw.exe`, and without it the given Python; `plan(platform='sunos5')` raises the new message.

## Verification
Runner's run, then I read the diff and run `python -m pytest -q tests/auto_runner/test_autoservice.py tests/auto_runner/test_docs_check.py` in the worktree.

## Spec check
First run: 3 findings (`run` must not need a plan; two existing tests refuse Windows; console window). All fixed in AA1/AA2 as suggested (plus no console for the watcher child). Second run: 2 findings (fakes into `main`, the logon user id). Fixed as suggested. Review limit reached.
