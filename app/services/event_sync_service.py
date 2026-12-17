"""Explicit QTM event transfer: user-requested import (sync) and push, never in the background."""
import json
import os
from pathlib import Path
import sys
from typing import NamedTuple, Optional

from app.services.event_store import EventStore, EventRevisionConflict, measurement_path, paths_match
from app.services.qtm_event_protocol import event_signature


def event_rpc_raw(command, args=None, port=50052):
    from app.services.settings_service import SettingsService
    directory = SettingsService().load_app_settings().qtm_grpc_location
    if directory not in sys.path:
        sys.path.insert(0, directory)
    import grpc
    import qtm_data_transfer_pb2 as pb
    import qtm_data_transfer_pb2_grpc as rpc
    with grpc.insecure_channel(f"localhost:{port}") as channel:
        response = rpc.QtmTkinterBridgeStub(channel).SendCommandToQtm(
            pb.CommandToQtm(command_name=command, command_args_json=json.dumps(args or {})), timeout=3)
    return response.success, response.message


def event_rpc(command, args=None, port=50052):
    from app.services.settings_service import SettingsService
    directory = SettingsService().load_app_settings().qtm_grpc_location
    if directory not in sys.path:
        sys.path.insert(0, directory)
    import grpc
    import qtm_data_transfer_pb2 as pb
    import qtm_data_transfer_pb2_grpc as rpc
    with grpc.insecure_channel(f"localhost:{port}") as channel:
        response = rpc.QtmTkinterBridgeStub(channel).SendCommandToQtm(
            pb.CommandToQtm(command_name=command, command_args_json=json.dumps(args or {})), timeout=3)
    if not response.success:
        raise RuntimeError(response.message)
    snapshot = json.loads(response.message)
    path = snapshot.get("measurement_path")
    if not path or not Path(path).is_absolute() or "events" not in snapshot:
        raise RuntimeError("QTM bridge lacks verified measurement identity; restart the updated QTM bridge")
    snapshot["measurement_path"] = os.path.normcase(str(Path(path).resolve()))
    return snapshot


def synchronize_pending(session, trial, remote, port=50052):
    """Hold a revision write lock through CAS/read-back; directly apply app changes to QTM."""
    store = EventStore(session)
    if not paths_match(remote["measurement_path"], measurement_path(session, trial)):
        return
    with store.transaction() as db:
        record = store.read(trial, db)
        if record is None:
            return
        job = record["job"]
        if not job or job["state"] != "pending":
            return
        local = record["payload"]["events"]
        current = event_signature(remote["events"])
        desired = event_signature(local)
        expected = json.loads(job["expected_remote"]) if job["expected_remote"] is not None else None
        if current != desired:
            # If QTM has NO events (e.g. file freshly opened in QTM),
            # never mark conflict — directly apply the app's events!
            # Only treat as conflict if QTM has non-empty events that deviate from expected.
            if current and (current != expected if expected is not None else True):
                db.execute("UPDATE event_sync_outbox SET state='conflict',diagnostic=? WHERE trial_id=? AND revision=?",
                           ("QTM timeline differs from the expected previous state", record["id"], record["revision"]))
                store.status(db, record, "QTM Conflict", "Review local and QTM events before choosing a version", remote["events"])
                return
        try:
            if current != desired:
                try:
                    verified = event_rpc("ApplyEventRevision", {"measurement_path": record["measurement_path"],
                        "revision": record["revision"], "expected_events": current, "events": local}, port)
                except Exception as rpc_err:
                    err_str = str(rpc_err)
                    if any(k in err_str for k in ("delete_event", "Unknown command", "Method not implemented", "has no attribute")):
                        # Fallback to bridge's direct ClearEvents + SetEvents protocol and read-back verification
                        from app.services.frame_coordinates import frame_to_time
                        event_rpc_raw("ClearEvents", {"trial_filename": trial}, port)
                        if desired:
                            formatted = [{"label": e["label"], "time": frame_to_time(e["frame"], remote["frame_rate"])} for e in local]
                            event_rpc_raw("SetEvents", {"trial_filename": trial, "events": formatted}, port)
                        verified = event_rpc("GetEventSnapshot", port=port)
                    else:
                        raise
            else:
                verified = remote  # Crash recovery/idempotence: already applied, no duplicate insertion.
            if (not paths_match(verified["measurement_path"], record["measurement_path"])
                    or event_signature(verified["events"]) != desired):
                raise RuntimeError("QTM read-back did not match the authoritative event revision")
            status = "QTM Synced" if verified.get("persistent") else "Save in QTM Required"
            db.execute("UPDATE event_sync_outbox SET state=?,diagnostic='' WHERE trial_id=? AND revision=?",
                       ("synced" if verified.get("persistent") else "timeline", record["id"], record["revision"]))
            db.execute("UPDATE trials SET remote_signature=? WHERE id=?", (json.dumps(desired), record["id"]))
            store.status(db, record, status)
        except Exception as error:
            db.execute("UPDATE event_sync_outbox SET state='failed',diagnostic=? WHERE trial_id=? AND revision=?",
                       (str(error), record["id"], record["revision"]))
            store.status(db, record, "Events Saved", str(error))


class QtmUnavailable(RuntimeError):
    """QTM cannot supply the requested trial; the message is written for the user."""


class SyncResult(NamedTuple):
    status: str  # updated, unchanged, kept, unavailable or failed
    message: str
    trial: Optional[str] = None  # the session trial open in QTM
    previous_count: int = 0
    info: Optional[dict] = None  # the app's event state after the sync


def _describe_rpc_error(error):
    code = getattr(error, "code", None)
    if callable(code) and getattr(code(), "name", "") in {"UNAVAILABLE", "DEADLINE_EXCEEDED"}:
        return "QTM is not reachable. Open QTM with this project so that its event bridge is running, then try again."
    text = str(error).removeprefix("RPC Error executing command: ")
    if "No measurement is open" in text:
        return "No measurement is open in QTM. Open the trial in QTM, then try again."
    return text


def read_open_trial(session, trials, port=50052):
    """Return (trial, snapshot) for the one listed trial that is open in QTM. Never writes anything."""
    try:
        remote = event_rpc("GetEventSnapshot", port=port)
    except Exception as error:
        raise QtmUnavailable(_describe_rpc_error(error)) from error
    matches = [trial for trial in trials if paths_match(measurement_path(session, trial), remote["measurement_path"])]
    if len(matches) != 1:
        active = Path(remote["measurement_path"])
        wanted = f"'{trials[0]}'" if len(trials) == 1 else "a trial of this session"
        raise QtmUnavailable(f"QTM has '{active.name}' open (session '{active.parent.name}'), not {wanted}. "
                             "Open the matching trial in QTM, then try again.")
    return matches[0], remote


def sync_qtm_events_to_session(session_dir, trial_filenames, port=50052, confirm_empty=None):
    """Import the events of the matching open QTM trial, including deletions. Only call on user request.

    QTM itself is never modified. ``confirm_empty(trial, saved_count)`` is asked
    before an empty QTM timeline removes every saved event.
    """
    from app.services.event_service import load_trial_events, save_trial_events
    try:
        trial, remote = read_open_trial(session_dir, trial_filenames, port)
    except QtmUnavailable as error:
        return SyncResult("unavailable", str(error))
    info = load_trial_events(session_dir, trial)
    saved = info["events"] if info else []
    current = event_signature(remote["events"])
    meta = dict(info["meta"]) if info else {}
    if current == event_signature(saved) and not meta.get("migration_conflicts"):
        if info:
            _mark_matching(session_dir, trial, current)
            info = load_trial_events(session_dir, trial)
        return SyncResult("unchanged", f"The app already matches QTM ({len(saved)} events).", trial, len(saved), info)
    if not current and saved and confirm_empty and not confirm_empty(trial, len(saved)):
        return SyncResult("kept", f"The {len(saved)} saved events were kept.", trial, len(saved), info)
    meta.pop("migration_conflicts", None)
    meta.update({name: remote[name] for name in ("frame_rate", "recording_start_frame", "initial_frame_offset",
                                                 "frame_convention", "total_frames") if name in remote})
    try:
        save_trial_events(session_dir, trial, remote["events"], meta=meta, provenance="qtm_sync", enqueue=False,
                          expected_revision=meta.get("event_revision", 0))
        _mark_matching(session_dir, trial, current)
    except Exception as error:
        return SyncResult("failed", f"The events read from QTM could not be saved: {error}", trial, len(saved),
                          load_trial_events(session_dir, trial))
    return SyncResult("updated", f"Imported {len(current)} events from QTM (previously {len(saved)}).",
                      trial, len(saved), load_trial_events(session_dir, trial))


def _mark_matching(session, trial, signature):
    """Remember the QTM timeline the saved revision matches: the baseline for a later explicit push."""
    store = EventStore(session)
    with store.transaction() as db:
        record = store.read(trial, db)
        db.execute("UPDATE trials SET remote_signature=? WHERE id=?", (json.dumps(signature), record["id"]))
        if record["job"] and record["job"]["state"] != "synced":
            db.execute("UPDATE event_sync_outbox SET state='timeline',diagnostic='' WHERE trial_id=? AND revision=?",
                       (record["id"], record["revision"]))
            store.status(db, record, "Events Saved")


def _pending_notice(session, trial, message):
    store = EventStore(session)
    with store.transaction() as db:
        record = store.read(trial, db)
        if record and record["job"] and record["job"]["state"] == "pending":
            store.status(db, record, "Events Saved", message)


def push_saved_events(session, trial, port=50052):
    """Write the saved revision to QTM. Only call on user request."""
    from app.services.event_service import load_trial_events
    info = load_trial_events(session, trial)
    if info is None:
        return False, "No committed events exist for this trial"
    if info["meta"].get("event_sync_status") == "QTM Conflict":
        return False, "QTM Event Conflict — review the differences before choosing a version"
    try:
        _, remote = read_open_trial(session, [trial], port)
    except QtmUnavailable as error:
        _pending_notice(session, trial, str(error))
        return False, str(error)
    store = EventStore(session)
    store.retry(trial, store.read(trial)["revision"])
    synchronize_pending(session, trial, remote, port)
    record = store.read(trial)
    if record["sync_status"] in {"QTM Synced", "Save in QTM Required"}:
        return True, f"✓ Events updated in QTM for '{trial}'"
    return False, (record["job"] or {}).get("diagnostic") or record["sync_error"] or record["sync_status"]


def resolve_event_conflict(session, trial, choice, revision, remote, port=50052):
    from app.services.event_service import save_trial_events, load_trial_events
    if not paths_match(remote["measurement_path"], measurement_path(session, trial)):
        raise ValueError("QTM measurement differs from the selected trial")
    store = EventStore(session)
    if choice == "local":
        old = store.read(trial)
        if old and old["payload"]["meta"].get("migration_conflicts"):
            meta = dict(old["payload"]["meta"])
            meta.pop("migration_conflicts")
            info = save_trial_events(session, trial, old["payload"]["events"], meta,
                                     provenance="manual_reconcile", expected_revision=revision)
            revision = info["meta"]["event_revision"]
        store.retry(trial, revision, event_signature(remote["events"]))
        synchronize_pending(session, trial, remote, port)
    elif choice == "qtm":
        current = event_rpc("GetEventSnapshot", port=port)
        if (not paths_match(current["measurement_path"], remote["measurement_path"])
                or event_signature(current["events"]) != event_signature(remote["events"])):
            raise EventRevisionConflict("QTM changed during conflict review; review again")
        old = store.read(trial)
        meta = dict(old["payload"]["meta"]) if old else {}
        meta.pop("migration_conflicts", None)
        meta.update({name: remote[name] for name in ("frame_rate", "recording_start_frame", "initial_frame_offset",
                                                   "frame_convention", "total_frames") if name in remote})
        info = save_trial_events(session, trial, remote["events"], meta, provenance="qtm_accepted",
                                 expected_revision=revision, enqueue=False)
        with store.transaction() as db:
            record = store.read(trial, db)
            db.execute("UPDATE trials SET remote_signature=? WHERE id=?", (json.dumps(event_signature(remote["events"])), record["id"]))
            store.status(db, record, "Save in QTM Required")
    else:
        raise ValueError("Choose the local or QTM version explicitly")
    return load_trial_events(session, trial)

