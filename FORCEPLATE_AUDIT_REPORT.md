# Force plate audit report

Date: 2026-12-18 (first version 2026-12-17). Branch `agent2`, worktree `forceplate`. Changes are uncommitted.

Patient sessions other than the reproduction case are labelled A to E. No names, dates of birth or operator names appear here.

> **Update, 18 December.** The separate analysis "Shriner Static (AMTI Optima)" described below has been merged into "Shriner Static". The single option exports corrected copies, saves the C3D files in the session folder and runs without a window. Where this report mentions two options, a folder under `QTM Export Copies`, or an export that stops when a trial has no force data, `steps.md` has the current behaviour.

## 1. Executive summary

**Original problem.** Processing the Foot Volunteer session repeatedly reports an error about "Force-plate 1".

**Confirmed cause.** The message comes from QTM, not from this application. Each recording has two force plates with "Calculate force" switched on:

| Plate in the recording | Type | State |
|---|---|---|
| `Amti Optima OR6-7-OP-1K-STT 10409M` | AMTI Gen5 digital | Configured, with recorded data |
| `Force-plate 1` | Generic analog | Never configured: no size, location or calibration |

QTM cannot calculate force from the second one, so it shows a "Force plate error" when it calculates force for each trial. The real force data comes from the Optima and is intact.

**Why AMTI support went missing.** The Optima definition was never committed to the live project file. Git only ever held the empty `Force-plate 1`. The lab's working copy had the Optima, and so did a local repair made on 20 November. That repair was overwritten on 25 November by a reset to `origin/main`.

**Second fault, 18 December.** Starting the new analysis in QTM printed "ERROR: Run pre.bat in the Shriners plugin folder to configure Optima export." `pre.bat` had been run, but only in the main checkout. It saves its result in a file that git ignores, so this worktree never had it. See section 4.

**Why QTM lists only "Force-plate 1".** That entry is the empty analog plate, not an AMTI plate under another name. The AMTI plate is in the project file. QTM does not list it while the amplifier is disconnected. See section 5.

**Implementation.** Complete:

1. The Optima is defined again in `Settings.qtmproj`, and the unconfigured plate is switched off.
2. The export helper that corrects existing recordings is back in the PAF menu. It now also handles 14 local recordings it used to skip.
3. The helper's launcher finds the installed environment without the saved file, and explains what is missing if there is none.
4. Three application faults are fixed: invented force values in a dialog, a guessed left foot, and a bare `KeyError`.

**Validation.** Verified in QTM 2026.3 on copies of the Foot Volunteer recordings: the error appears with the old settings and does not appear after the correction. The export and the application both complete. Capture with the plate connected has not been tested.

## 2. Environment

| Item | Value |
|---|---|
| Worktree | `C:/Users/ADMIN/Music/forceplate`, confirmed with `git worktree list` |
| Branch and initial commit | `agent2`, `0f8d25f` |
| Initial status | Clean |
| QTM | 2026.3 (build 18360) |
| Python | 3.11.18, conda environment `python-example` |
| Main packages | ezc3d, olefile, pywin32, PySide6, from that environment |
| Test packages | pytest and pypdf, installed in a temporary folder only |

On 17 December QTM was only read, because it held unsaved work. On 18 December it had this worktree's project open and no trial, so disposable copies were opened and exported in it. Application runs had the QTM ports blocked.

## 3. Model PAF audit

Folder: `Shriners_Gait_Model_PAF_v1.0/Shriners_Gait_Model_PAF_v1.0`. Its `Settings/` subfolder is empty. The configuration is in the files beside it.

| File | Role for force plates |
|---|---|
| `Settings.qtmproj` | QTM project: plate list, calculate-force flags, geometry, calibration. Binary OLE file |
| `Settings.qtmproj.ver_*` | QTM's own older backups. Generic plate only |
| `Settings.paf` | Defines the analyses in QTM. Contains no plate definitions |
| `Templates/prepare_optima_export.py`, `.bat` | Exports corrected copies of a session. Nothing called it before this change |
| `Templates/run_python_example.bat` | Only activates conda. The C3D export is done by QTM itself |
| `Templates/Py3_*.py` | Older engine copies. The desktop app uses `Gait-lab-Vicon-to-QTM/` |

**How each question is answered by the code**

1. *Available plates:* the C3D's `FORCE_PLATFORM` group, read by ezc3d in `ProcessForceplateData`.
2. *Required plates:* none. The foot model runs without one, and then has no moments or powers.
3. *Numbering:* position in the C3D, starting at zero, so `FP0` is the first plate. QTM's `Force-plate 1` is a name, not an index. They are unrelated.
4. *Data from QTM:* through the exported C3D. `GetForcePlate` is imported but no longer used for forces.
5. *Settings:* QTM uses the settings stored in each recording, not the current project's, unless the file is reprocessed with project settings.
6. *Missing plate error:* QTM's force calculation (section 4), or a plate ID absent from the C3D.

**Assumptions found**

| Assumption | Where | Result |
|---|---|---|
| Plate name fixed to serial 10409M | export helper | Other plates rejected. Fixed |
| Numeric property IDs fixed (29, 30, 49 and so on) | export helper | IDs differ between files, so some recordings were skipped. Fixed |
| Unassigned trial uses `FP0` for the left foot | dynamic analysis page | Guessed side. Fixed |
| A left or right note always means `FP0` | dynamic analysis page | Wrong with several plates. Fixed |
| No plate found, so show an invented one at −850 N | force plate dialog | Invented data. Fixed |
| No plates given, so first is left and second is right | engine, command line only | Not used by the app. Left as is |

## 4. Original error

**Session.** The requested `foot_volunteer_111` is `Foot_Volunteer_11111`, session `2026-11-17_1` (one static and five dynamic trials). A tracked backup, `Foot_Volunteer_111226_original_2026-11-13`, has the same plate fault.

**Message.** The text inside `QTM.exe`, title "Force plate error", source file `ForceStep.cpp`:

> The force plate '%s' has incorrect analog channels and will be disabled.

With this recording, `%s` is `Force-plate 1`. The wording "No Force Plate 1" does not exist in the application or in QTM.

**Reproduced in QTM, 18 December**

Two copies of Dynamic 4 were opened and exported to C3D. The only difference was the calculate-force flag of `Force-plate 1`.

| Copy | Line in QTM's message log |
|---|---|
| Uncorrected | `Force plate error: The force plate 'Force-plate 1' has incorrect analog channels and will be disabled.` |
| Corrected | No error |

The two C3D files are byte-identical, so the correction does not change the data. Under scripting QTM writes this message to its log. I did not see it as a pop-up window.

There is no Python traceback for this message, because QTM produces it. In the application, the session processed 5 of 5 trials before any change.

**The pre.bat error**

| Question | Finding |
|---|---|
| Where does it come from? | `Templates/prepare_optima_export.bat`, started by the analysis "Shriner Static (AMTI Optima)" |
| What does it check? | `.env.python-example` in the plugin folder, and `python.exe` in the folder named there |
| Was `pre.bat` run? | Yes, on 14 December, in the main checkout only. It saved the correct environment |
| Why did it fail here? | QTM had the `forceplate` project open. Git ignores the file, so a new worktree or clone does not get it. The `dynamic` worktree lacks it too |
| Was anything else missing? | No. The shared `python-example` environment is installed and works |

The failing command window was still open and was captured. I added this menu entry on 17 December without running it from a worktree, which is why the fault was not found then.

**The session.xml error, 18 December 00:39**

After the launcher fix, the analysis started from QTM failed with `[WinError 2]` for `session.xml` in QTM's program folder. QTM had started the script there, and the script assumed the session folder. The PAF documentation says the starting folder defaults to the session folder, but that did not happen here. `Settings.paf` now passes `$WorkingDirectory$`, and the script checks for `session.xml` before it starts. My earlier test had set the folder by hand and so missed this. See `steps.md`.

**Related application error**, reproduced by requesting a plate the trial does not have:

```
Before: KeyError: 'FP1'          (Py3_DynamicMain.py, kinetics section)
After:  ValueError: Force plate FP1 (left) is not in this trial's C3D (recorded plates: FP0). ...
```

## 5. Root cause analysis

### History

| When | Commit or event | Plate definition |
|---|---|---|
| 21 Feb 2025 | Session E recordings | Only the Optima |
| 14 Sep 2026 | Session A recordings | Optima and empty `Force-plate 1` |
| 17 Oct 2026 | `5c19df8`, first commit of `Settings.qtmproj` | Only empty `Force-plate 1`, switched on |
| 18 Oct 2026 | Session B recordings | Only the Optima. This is the working setup |
| 19 Oct 2026 | `e6b06a1`, last commit before 22 October | Only empty `Force-plate 1` |
| 22 Oct 2026 | Lab folder `OCT22`, a checkout of `e6b06a1` | Only the Optima, as an **uncommitted** change |
| 27 Oct 2026 | Session C recordings. The Foot Volunteer files hold the same force data | Both plates switched on |
| 20 Nov 2026 | Local repair in the main checkout | Optima on, generic off. Not committed at the live path |
| 25 Nov 2026 22:58 | Reflog: `reset: moving to origin/main` | Repair lost. `Settings.paf` has the same time stamp |
| 25 Nov 2026 23:49 | `a95bee7` | Copies of the repair committed under `output/`, plus the helper script |
| 25 Nov 2026 23:49 | `e7c1af2`, under a minute later | `output/` deleted. Helper kept, but nothing calls it |
| 13 Dec 2026 | `3d311c1` | Only empty `Force-plate 1`. Current state |

So the AMTI plate **was** in use before 22 October, as you remembered, but in the lab's working file and not in any commit. No commit removed it from the live file. All 17 commits that touched `Settings.qtmproj` were checked.

**Versions before 22 August.** There are none in git, in any year. GitHub shows the repository was created on 17 October 2026, and the first commit is `8b9788f` from that day. I cloned it for inspection and checked all 51 commits on all branches and the pull request reference. They hold 27 distinct project files. Three define the Optima as a digital plate, and all three are copies under `output/` from `a95bee7`.

The February 2025 recordings are the older evidence. They hold the same Optima definition as today:

| Setting | Feb 2025 | Sep to Nov 2026 | Restored project |
|---|---|---|---|
| Plate, amplifier | 10409M, 4233 | Same | Same |
| Size and corners | 463.55 × 508 mm, corners as in section 7 | Same | Same |
| COP threshold | 8 N | 10 N | 10 N |
| Sync camera | 23107 | 23107 | Not set |
| `Force-plate 1` | Absent | Present in some sessions | Present, off |

Recordings from 2023 use a different Optima, `BMS400600-2K` 12041R, with other corners. That definition was not used.

One limit: the `OCT22` project file was last saved on 24 November. The evidence for the October setup is the 18 October recordings, which carry the same definition.

### Hypotheses

| Hypothesis | Result |
|---|---|
| Missing plate definition in the PAF project | **Confirmed** |
| Unconfigured plate enabled in the recordings | **Confirmed**, direct cause of the dialog |
| Wrong analog channels | Confirmed only for the empty plate. It has no analog hardware behind it |
| Incorrect parsing of settings | Confirmed in the export helper (fixed property IDs) |
| Wrong assumption about the number of plates | Confirmed in the app, not the cause of the dialog |
| Unsupported hardware | Ruled out. QTM calculates the Optima correctly |
| Zero-based or one-based indexing | Ruled out. `FP0` and `Force-plate 1` are unrelated |
| Missing force data in the recording | Ruled out. 4,000 samples at 1,200 Hz in Dynamic 4 |
| Missing Optima calibration | Ruled out for these recordings. They hold calibrated force |
| QTM version or SDK fault | No evidence found |

**Unknown:** who added the empty plate to the lab project between 18 and 27 October, and why.

### What QTM shows

Checked in QTM on 18 December. Both dialogs were cancelled.

| Where | Plates listed |
|---|---|
| Project Options > Force Data | `Force-plate 1`, not ticked |
| File reprocessing > Force Data, for the recording | `Force-plate 1` and `Amti Optima OR6-7-OP-1K-STT 10409M`, both ticked |
| Project file saved by QTM at 00:02 | `Force-plate 1`, off. Optima 10409M, on |

So QTM opened the restored project, kept the AMTI plate and saved it again, but does not list it. "Input Devices" showed only the camera system. I conclude that the list hides digital plates whose device is not connected. This was not tested with the amplifier connected. The main and `dynamic` projects still have only `Force-plate 1`, switched on.

### Installed, configured, recorded, recognised

| Stage | Optima | `Force-plate 1` |
|---|---|---|
| Physically installed | Serial 10409M, amplifier 4233, from the recordings | No evidence of one |
| In the committed project, before | No | Yes, empty |
| In the recording settings | Yes | Yes, empty |
| Data recorded in the trial | Yes | No |
| Valid force and moment samples | Yes | No |
| Recognised by the application | Yes, as `FP0` | Not exported |

## 6. Official documentation

The QTM pages were read from the manual installed with version 2026.3. Links are to the online equivalents.

| Topic | Finding | Source |
|---|---|---|
| Plate list | The "Calculate force" box decides which plates are used. "Add plate" is for analog plates, and "Define Plates" is for digital ones | [Force data](https://docs.qualisys.com/qtm/content/project_options/force_data.htm) |
| Removing plates | "Define Plates" may overwrite plates already listed | Same page |
| AMTI digital | With a calibration chip, the location is the only processing setting needed. Older plates take the matrix from AMTI NetForce | [AMTI digital](https://docs.qualisys.com/qtm/content/project_options/amti_gen5.htm) |
| Names | The default name has the model and serial number | Same page |
| Sync and rate | A sync source camera must be chosen. For C3D, the force rate must be a multiple of the marker rate | Same page |
| Which settings apply | Recording settings by default, project settings only if chosen | [Reprocessing](https://docs.qualisys.com/qtm/content/processing_measurement/reprocessing_a_file.htm) |
| Force calculation | Analog plates need type, calibration, channels and location | [Force calculation](https://docs.qualisys.com/qtm/content/processing_measurement/force_data_calculation.htm) |
| Location | Corners are in lab coordinates. For most plates local Z points down | [Location](https://docs.qualisys.com/qtm/content/processing_measurement/force_plate_location.htm) |
| Future support | This AMTI integration is marked legacy and will be discontinued in a later release | QTM release notes, installed with 2026.3 |
| RT protocol | Plate index starts at 1. Only the location can be changed remotely | [RT protocol](https://docs.qualisys.com/qtm-rt-protocol/) |
| PAF options | "Do not wait for Application" and "Export session" are documented | [PAF documentation](https://github.com/qualisys/paf-documentation) |
| C3D Type 2 | Channels hold calculated forces and moments. Corner order sets the rotation | [c3d.org Type 2](https://www.c3d.org/HTML/Documents/type24.htm) |
| AMTI model | OR6-7 is the former name of the 464 × 508 mm plate. It is supplied with the OPT-SC amplifier | [AMTI BMS464508](https://www.amti.biz/product/bms464508/) |

The AMTI and PAF findings come from search summaries of those pages. I did not read AMTI's axis convention in an AMTI document. The axes used here come from the recordings.

**Is an AMTI-specific definition needed?** In QTM, yes, so that it knows the device and its location. In the application, no. It uses QTM's calibrated output through the C3D.

## 7. AMTI integration

| Item | Value | Source |
|---|---|---|
| Model | Optima `OR6-7-OP-1K-STT`, flagged `Is Optima` | Recording settings |
| Serial, amplifier | 10409M, 4233 | Recording settings |
| Size | 463.55 × 508 mm | Recording settings |
| Corners (mm) | (508,464,0) (508,0,0) (0,0,0) (0,464,0) | Recording settings |
| COP threshold | 10 N | Recording settings |
| Rates | Force 1,200 Hz, markers 120 Hz | C3D |
| C3D channels | 1 to 6: Fx, Fy, Fz, Mx, My, Mz | C3D |
| Units | N, N·mm, mm | C3D |
| Axes | local X = lab Y, local Y = lab X, local Z = lab −Z | Checked against QTM |

A second Optima, `BMS400600-2K` serial 12041R, appears in older sessions. The export helper supports both.

**Calibration.** None was added or applied. The plate sends calibrated values, and the engine uses them once. The C3D calibration matrix is zero, as this plate type does not use it.

**Identification.** A plate counts as unconfigured only if it is an analog plate with no size, corners, type, model or calibration, and its channels are still the defaults. The name is not used. It is switched off only if another enabled plate has recorded data. Otherwise the export stops with a message.

## 8. Implementation changes

| File | Change | Reason |
|---|---|---|
| `Settings.qtmproj` | Added the Optima. `Force-plate 1` switched off, not removed | Restores the lab definition and keeps generic analog support |
| `Settings.paf` | Added the analysis "Shriner Static (AMTI Optima)", which passes the session folder. The original is unchanged | The helper was not reachable |
| `Templates/prepare_optima_export.py` | `_schema`, `_items`, `_fields` and `_force_flag_offsets` read property names from the file. Fixed IDs, plate name and serial removed | IDs differ between files |
| `Templates/prepare_optima_export.bat` | Uses the saved environment if it works. Otherwise it looks in the standard Conda folders for `python-example` and tests it. If none works, it names the file checked and the `pre.bat` to run | A new worktree or clone has no saved file. It also takes the session folder as an argument, because QTM may start it elsewhere |
| `Gait-lab-Vicon-to-QTM/Py3_Utils.py` | New `require_recorded_plates` | Clear message for a missing plate |
| `Gait-lab-Vicon-to-QTM/Py3_DynamicMain.py` | Calls that check before using plates | Same |
| `app/ui/widgets/force_plate_dialog.py` | Removed the invented plate and the use of another trial's C3D. Shows the reason and disables saving | No invented or substituted data |
| `app/ui/pages/dynamic_analysis_page.py` | New `_force_plate_config_for`. Unassigned trials are detected or get no plate. Notes use the plate that foot struck | No guessed sides |
| `tests/test_force_plate_settings.py`, `tests/test_optima_launcher.py` | New tests | Regression cover |
| `Settings.qtmproj.ver_100-119` | Not edited by me. QTM replaced its own backup when it opened the project | – |

`Settings.qtmproj` was also saved again by QTM after my edit, in its newer format. The plate definitions are unchanged.

**Project file, before and after**

| Plate | Before | After |
|---|---|---|
| `Force-plate 1` | On, empty | Off, empty |
| Optima 10409M | Absent | On, same geometry as the recordings |

The definition comes from the settings committed in `a95bee7`. A sibling copy in that commit shows signs of having been opened and saved by QTM. Only the AMTI entry was taken, because the old file also held outdated script paths. In my edit, two of the five streams changed, and every changed byte was accounted for: the new plate, the plate list, shifted item numbers and the one flag. `Workspace Old` and the version streams are unchanged.

**Behaviour change to know about.** A trial with no note and no clear foot contact used to be processed with `FP0` as left. It now has no moments or powers until someone assigns a plate.

## 9. Foot Volunteer validation

Run through the real `DynamicAnalysisPage` on disposable copies.

| Check | Before | After |
|---|---|---|
| Session loads, calibration ready | Yes | Yes |
| Foot model active | Yes | Yes, 26 changing foot curves per trial |
| Trials processed | 5 of 5 | 5 of 5 |
| GCD values | Reference | Identical in all 188 fields |
| Second run | – | Identical |
| Unconfigured plate in export copies | On in 6 of 6 | Off in 6 of 6, one byte changed in each |

| Trial | Plate and foot | Peak vertical force | Body weight (50 kg entered) | Curves for that side |
|---|---|---:|---:|---:|
| Dynamic 4 | `FP0`, left | 577.7 N | 1.175 | 21 |
| Dynamic 5 | `FP0`, right | 618.1 N | 1.258 | 21 |
| Dynamic 6 | `FP0`, right | 588.5 N | 1.198 | 21 |
| Dynamic 7 | `FP0`, right | 627.4 N | 1.278 | 21 |
| Dynamic 8 | `FP0`, left | 581.5 N | 1.181 | 21 |

The foot side from the trial notes agrees with the independent COP and marker check in all five trials.

**Against QTM's own force data** (Dynamic 4, read live from QTM, all 4,000 samples):

| Quantity | Largest difference |
|---|---|
| Force | 1.1 × 10⁻¹³ N |
| Moment | 4.5 × 10⁻¹³ N·mm |
| COP, loaded samples | 1.5 × 10⁻⁵ mm |
| Loaded samples at 10 N or more | 762 in both |

Vertical GRF in the GCD matches a separate calculation from the C3D to within 3 × 10⁻⁶ body weight in all five trials. This also checks timing between force and markers.

Checksums of the original `.qtm`, `.c3d` and `session.xml` files were unchanged after the runs.

## 10. Regression tests

| Test case | Expected result | Actual result | Status | Evidence |
|---|---|---|---|---|
| Foot Volunteer, app workflow | 5 trials, same values | 5 of 5, identical | Pass | Real recording |
| Session B, a different patient, Optima only | Same values | 20 of 20, identical | Pass | Real recording |
| Another foot model patient | Same values | Session C is the same recording under another name, so it proves nothing new | **Not available** | Force samples identical |
| All 178 local recordings, settings scan | Same as the old helper, or better | 52 with the same result, 14 newly handled, 112 left alone | Pass | Real recordings, read only |
| AMTI Optima, two models | Recognised, unchanged | Recognised, unchanged | Pass | Real recordings |
| Configured analog plates, two-plate session D | Not changed | Not changed | Pass | Real recording, settings only |
| Export copies | One byte per faulty file | 6 bytes in 6 files | Pass | Real recording |
| Single plate | Processed | Processed | Pass | Real recording |
| Several plates | All listed | `FP0` and `FP1` listed | Pass | Synthetic only |
| No force plate in the C3D | Clear message, or kinematics only | Both as expected | Pass | Copy with the plate removed |
| Plate configured, nothing recorded | Export stops with a reason | Stops with a reason | Pass | Synthetic only |
| Plate recorded but unloaded | No side assigned | No side assigned | Pass | Real static trial |
| Differently named plates | Name ignored | Name ignored | Pass | Synthetic |
| Repeated processing | Same values | Identical | Pass | Real recording |
| Uncorrected and corrected copy in QTM | Error only for the uncorrected one | As expected, C3D files identical | Pass | QTM message log |
| Restored project opened in QTM | Loads and keeps the Optima | Loaded, kept and saved by QTM | Pass | Project file |
| Analysis started from the QTM menu, before the fix | – | The pre.bat error | Reproduced | Captured window |
| The same command after the fix | Six C3D files, no plate error | 6 of 6, no plate error | Pass | QTM message log |
| Exported session in the application | Five valid GCD files | 5 of 5, same peaks as section 9. Force, moment and COP equal to the session's earlier exports | Pass | Real recording |
| Launcher: saved file valid, absent, stale, or no working environment | Runs, or explains what to do | As expected | Pass | Stand-in folders |
| Same command from QTM's program folder, with the session folder passed | Session found | Found, 6 recordings prepared. Then stopped, because QTM had another project open | Pass | Command output |
| New `Settings.paf` started from the QTM menu | Six C3D files | Not run | **Not tested** | Needs this project open in QTM |
| Amplifier connected, live capture | AMTI plate listed, valid force | Not run | **Not tested** | Needs the lab |

The command after the fix was started by me with the same command line and folder that QTM uses, not from the QTM menu. Its output went to a temporary folder.

**Full test suite** on 17 December, run in a separate copy with QTM blocked. After the launcher changes I ran only the force plate, launcher and related tests, and all passed.

| Code | Passed | Failed | Skipped |
|---|---:|---:|---:|
| Before | 381 | 75 | 26 |
| After | 402 | 75 | 26 |

The same 75 tests fail in both runs. Most are in the calibration saving and patient data tests. I did not investigate them, as they fail without these changes. The 21 extra passes are the new tests. The recorded-data tests in `test_optima_reference_trials.py` skip here, because patient data is not in this worktree.

## 11. Remaining issues and limitations

1. **The AMTI plate is not visible in Project Options without the amplifier.** Do not add it by hand with "Add Plate". That creates an analog plate with no calibration, which is the original fault.
2. **Existing recordings still hold the faulty setting.** The project fix covers new captures. For old ones, use the new analysis or reprocess the file with project force settings.
3. **The original "Shriner Static" analysis is unchanged** and will still show the dialog for old recordings.
4. **Sync camera.** The project has no AMTI sync camera set (serial 0). Every recording checked with this plate, from February 2025 on, used camera 23107. I did not set it, because the current wiring cannot be checked from here.
5. **The plate location must match the lab's current calibration.** It is copied from the recordings. If the plate or the origin has moved, survey the corners again.
6. **All 128 local C3D files have exactly one plate,** so kinetics with two plates are not validated. Only one independent foot model recording exists here.
7. **No live capture was tested.** There was no plate connected.
8. **Body mass of 50 kg** is taken from the session. Moments and powers scale with it.
9. **QTM will drop this AMTI integration** in a later release. Plan a move to the new AMTI USB integration.
10. **The settings file is binary.** Merges cannot combine two versions, so one side silently wins. That is how the definition stayed lost.

## 12. Manual verification

Work on a copy of the project folder and a copy of the session.

**Project settings, amplifier not connected**

1. In QTM, open Project Options > Processing > Force Data.
2. Check that `Force-plate 1` is listed and **not** ticked. The AMTI plate will not be listed.
3. Press Cancel.

**Existing recordings**

1. Save and close any open trial in QTM.
2. Select the Foot Volunteer session. From Start Processing, choose "Shriner Static (AMTI Optima)".
3. Six "Exported" lines should follow, and a folder opens.
4. Check that QTM's Messages window shows no "Force plate error" for these files.
5. Open that folder's `session.xml` in the application and process the dynamic trials.
6. Check that five GCD files are created and the peaks match section 9.

The exported folder is under `%LOCALAPPDATA%\Shriners\QTM Export Copies` and holds patient data.

**At the lab, before collecting data**

1. Connect the amplifier, restart QTM, and check that Force Data now lists plate 10409M, ticked. Check amplifier 4233.
2. Choose the sync source camera and the 10 times multiplier.
3. Check the plate corners against the current calibration.
4. Zero the plate, then record a known weight at the centre and near each corner. Check vertical force and COP.

## 13. Final verdict

**Partially resolved.** The plate error is resolved in QTM, and processing works in the application. Starting the export from the QTM menu with the latest fix, and live capture, are not verified.

| Issue | Status |
|---|---|
| "Force-plate 1" error on existing recordings | Correction verified in QTM on copies |
| pre.bat error | Fixed and verified. `pre.bat` has since been run here too |
| session.xml error | Fixed. Verified from the command line, not yet from the QTM menu |
| AMTI definition missing from the project | Restored, and kept by QTM |
| AMTI plate listed in Project Options | Expected once the amplifier is connected. Not tested |
| New captures with the AMTI plate | Not tested. The sync camera must be set at the lab |
