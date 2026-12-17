# Steps taken on 18 December 2026

All changes are in the `forceplate` worktree. Nothing is committed.

## The fault

Running "Shriner Static (AMTI Optima)" in QTM gave:

```
[WinError 2] The system cannot find the file specified: 'C:\\Program Files\\Qualisys\\Qualisys Track Manager\\session.xml'
```

QTM started the script in its own program folder. The script expected to start in the session folder. QTM had written `session.xml` in the right place, at 00:39, but the script looked in the wrong one.

My earlier test missed this, because I set the starting folder by hand.

## What I did

1. Looked up how QTM passes the session folder. The [PAF documentation](https://github.com/qualisys/paf-documentation) gives `$WorkingDirectory$` for this.
2. Changed `Settings.paf` to pass `$WorkingDirectory$` to the script.
3. Changed `Templates/prepare_optima_export.bat` to use that folder. If it has no `session.xml`, the script stops and says what to do.
4. Added tests for this in `tests/test_optima_launcher.py`. The 30 launcher, force plate settings and PAF tests pass.
5. Ran `pre.bat` in this folder. It finished without errors.
6. Ran QTM's command from QTM's program folder, the way QTM did.

| Command | Result |
|---|---|
| Old, without the session folder | Stops and explains. This is the fault you saw |
| New, with the session folder | Finds the session and prepares all 6 recordings. Then stops, because QTM had the `dynamic` project open |

## What pre.bat changed

| Item | Change |
|---|---|
| `python-example` environment | Added `pypdf` 7.4.1. Nothing else changed |
| QTM's own Python | Checked only. Nothing installed |
| New files in this folder | `.env`, `.env.python-example`, `.env.python-example-packages.txt`, `.env.qtm-packages.txt`. Git ignores all four |

The note "pre.bat has not been run in this folder" no longer appears.

## What you need to do

1. In QTM, open the project in `C:\Users\ADMIN\Music\forceplate\Shriners_Gait_Model_PAF_v1.0\Shriners_Gait_Model_PAF_v1.0`. At 00:42 QTM had the `dynamic` project open, which does not have these fixes. Both projects have the same name in QTM's title bar.
2. If this project was already open, close it and open it again, so that QTM reads the new `Settings.paf`.
3. Follow "One option, no terminal window" below. It replaces the two options.

# One option, no terminal window

## What changed

1. `Settings.paf` has one analysis, "Shriner Static". The "(AMTI Optima)" entry is gone.
2. It exports every ticked trial from corrected copies and saves the C3D files **in the session folder**. The application reads them from there.
3. It replaces the old C3D files only after every trial has exported. If something fails, the old files stay.
4. The export runs without a window. A black window still flashes briefly, because QTM starts scripts through Command Prompt.
5. If something fails, a message box says why. Details are in `%LOCALAPPDATA%\Shriners\QTM Export\export.log`. A setup problem, such as missing Python, still shows in the black window.
6. When it finishes, the session folder opens.
7. A trial without force plate data no longer stops the export. The other trials are saved and a message names that trial.
8. The temporary copies are deleted after each run.

## Test

Run in QTM 2026.3 on the Foot Volunteer session, with the command line that `Settings.paf` gives QTM:

| Check | Result |
|---|---|
| Trials exported | 6 of 6, in about 4 seconds |
| Black window | Closed after 0.4 seconds |
| C3D files in the session folder | Replaced, identical to the ones before |
| "Force plate error" in QTM's log | None from this run |
| Force plate, launcher and PAF tests | 37 pass |

The failure cases were tested with a simulated QTM: a failed trial, a C3D file that cannot be replaced, and a trial without force data.

## What you need to do

1. Close the project in QTM and open it again, so that QTM reads the new `Settings.paf`. Until then the menu still shows two options.
2. Select the session and choose Start Processing > "Shriner Static".

## Not tested

The new single option has not been started from QTM's own menu, because the project has to be reopened first. It starts the same script in the same way as the previous version. That version completed twice at 00:45, in runs I did not start, so passing the session folder from QTM's menu appears to work.

## Leftover folders

Those two runs left copies of the recordings in `%LOCALAPPDATA%\Shriners\QTM Export Copies`. The new version does not use that folder. It holds patient data. I did not delete it.
