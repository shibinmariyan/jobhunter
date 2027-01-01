import argparse
import json
import os
import uuid
from pathlib import Path
from zipfile import BadZipFile

from cryptography.fernet import Fernet, InvalidToken

import live_search
from job_providers import FEEDS
from career_import import import_career, latest
from queue_demo import dashboard, prepare
from resume_registry import import_collection, require_resume, ResumeRequired
from resume_location import configured_location, resume_location
from sources import canonical, connect, ingest, now

DEFAULT_RESUME_DIR = Path(__file__).resolve().parent / "resume"


def archive_paths(directory):
    if directory:
        root = directory.expanduser().resolve()
        return root, root / "key"
    legacy = Path.home() / ".local/share/jarvis"
    root = Path.home() / ".local/share/job-hunter"
    if (legacy / "archive.sqlite").exists():
        if (root / "archive.sqlite").exists():
            raise ValueError("Both archive locations exist. Reconcile them before continuing.")
        root = legacy
    return root, Path.home() / ".config" / root.name / "key"


def open_archive(args, cli):
    root, key_path = archive_paths(args.data_dir)
    key = os.environ.get("JOB_HUNTER_KEY") or os.environ.get("JARVIS_KEY")
    if not key:
        if args.command in {"init", "onboard"} and not key_path.exists() and not (root / "archive.sqlite").exists():
            key_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with key_path.open("xb") as handle:
                handle.write(Fernet.generate_key())
        if not key_path.is_file() or (os.name != "nt" and key_path.stat().st_mode & 0o077):
            cli.error("Run onboard with your résumé or supply the existing private archive key.")
        key = key_path.read_text().strip()
    cipher = Fernet(key.encode())
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = connect(root / "archive.sqlite")
    row = db.execute("SELECT payload FROM source LIMIT 1").fetchone()
    if row:
        cipher.decrypt(row[0])
    return root, db, cipher, key.encode()


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser(prog="job-hunter")
    cli.add_argument("--data-dir", type=Path, help="Use a separate local archive and key")
    commands = cli.add_subparsers(dest="command", required=True)
    web = commands.add_parser("dashboard", help="Open the local Job Hunter dashboard")
    web.add_argument("--port", type=int, default=8765)
    web.add_argument("--no-browser", action="store_true")
    commands.add_parser("init", help="Initialize a private local archive")
    onboard = commands.add_parser("onboard", help="Submit your résumé and initialize your private candidate archive")
    onboard.add_argument("resume", type=Path, nargs="?", default=DEFAULT_RESUME_DIR,
                         help="PDF, DOCX or directory of résumés (defaults to the project resume/ folder)")
    onboard.add_argument("--mapping", type=Path, help="Optional private source-linked evidence mapping")
    configure = commands.add_parser("configure", help="Set your job-search preferences")
    for name in ("role", "location", "skill", "board", "exclude"):
        configure.add_argument("--" + name, action="append", default=[],
                               required=name == "role")
    for name in ("country", "country-code", "state", "city"):
        configure.add_argument("--" + name)
    configure.add_argument("--all-locations", action="store_true",
                           help="Search without using the résumé location")
    configure.add_argument("--source", action="append", choices=FEEDS, default=[])
    configure.add_argument("--include-remote", action="store_true")
    commands.add_parser("locate", help="Inspect the location reported in your imported résumés")
    commands.add_parser("search", help="Check configured public job sources")
    inspect_search = commands.add_parser("search-report", help="Inspect a private search report and review identifiers")
    inspect_search.add_argument("--run-id")
    confirm = commands.add_parser("confirm-review", help="Confirm a reviewed job's essential criteria locally")
    confirm.add_argument("--run-id", required=True)
    confirm.add_argument("--job-id", required=True)
    confirm.add_argument("--snapshot-hash", required=True)
    for field in ("employer-identity", "technical-fit", "practical-fit", "work-authorization", "risk-reviewed"):
        confirm.add_argument("--confirm-" + field, action="store_true", required=True)
    confirm.add_argument("--evidence-id", action="append", default=[])
    confirm.add_argument("--evidence-note-file", type=Path)
    mark = commands.add_parser("mark", help="Record your own application status")
    mark.add_argument("--url", required=True)
    mark.add_argument("--status", required=True, choices=[
        "shortlisted", "submitted", "interviewing", "rejected", "offer", "withdrawn", "skipped", "closed"])
    demo = commands.add_parser("demo", help="Prepare synthetic jobs offline")
    demo.add_argument("--out", type=Path, default=Path("demo"))
    imp = commands.add_parser("import")
    imp.add_argument("kind", choices=["engineering","architecture","applied-ai","evidence","tracker"])
    imp.add_argument("path", type=Path)
    mode = imp.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--commit", metavar="PREVIEW")
    collection = commands.add_parser("import-resumes")
    collection.add_argument("directory", type=Path)
    collection.add_argument("--mapping", type=Path)
    collection_mode = collection.add_mutually_exclusive_group(required=True)
    collection_mode.add_argument("--dry-run", action="store_true")
    collection_mode.add_argument("--commit", metavar="PREVIEW")
    career = commands.add_parser("import-career")
    career.add_argument("directory", type=Path)
    career_mode = career.add_mutually_exclusive_group(required=True)
    career_mode.add_argument("--dry-run", action="store_true")
    career_mode.add_argument("--commit", metavar="PREVIEW")
    commands.add_parser("doctor", help="Check local archive integrity and rendering prerequisites")
    commands.add_parser("metrics", help="Inspect aggregate discovery metrics")
    export = commands.add_parser("export", help="Export a private job history summary")
    export.add_argument("--format", choices=["markdown", "csv"], required=True)
    export.add_argument("--out", type=Path, required=True)
    prepare_packet = commands.add_parser("prepare", help="Generate a private draft packet for a discovered job")
    prepare_packet.add_argument("--url", required=True)
    prepare_packet.add_argument("--variant", choices=["engineering", "architecture", "applied-ai"])
    prepare_packet.add_argument("--source", help="Select an imported résumé filename or SHA-256")
    run = commands.add_parser("run", help="Run the local preparation worker")
    run.add_argument("--mode", choices=["prepare"], default="prepare")
    run.add_argument("--timezone", default="UTC", help="IANA timezone for scheduling")
    run.add_argument("--scheduled-date", help="Local date in YYYY-MM-DD format")
    run.add_argument("--supplementary", action="store_true")
    run.add_argument("--dry-run", action="store_true")
    resume = commands.add_parser("resume", help="Resume an incomplete local worker run")
    resume.add_argument("--run-id", required=True)
    status = commands.add_parser("status", help="Inspect worker run status")
    status.add_argument("--run-id")
    backup = commands.add_parser("backup", help="Create a private encrypted archive backup")
    backup.add_argument("--out", type=Path, required=True)
    verify_backup = commands.add_parser("verify-backup", help="Verify a backup using the archive key")
    verify_backup.add_argument("--path", type=Path, required=True)
    restore = commands.add_parser("restore-backup", help="Restore a verified archive to a new SQLite file")
    restore.add_argument("--path", type=Path, required=True)
    restore.add_argument("--out", type=Path, required=True)
    form_preview = commands.add_parser("form-preview", help="Review proposed fields and attachments locally")
    form_preview.add_argument("--packet-id", required=True)
    form_preview.add_argument("--fields", type=Path, help="Private JSON object of candidate-entered field values")
    form_preview.add_argument("--attach-resume", action="store_true")
    form_approve = commands.add_parser("form-approve", help="Approve an exact local form review")
    form_approve.add_argument("--review-id", required=True)
    form_approve.add_argument("--review-hash", required=True)
    for name in ("form-revoke", "form-status"):
        form_command = commands.add_parser(name, help="Revoke or inspect a local form approval")
        form_command.add_argument("--approval-id", required=True)
    commands.add_parser("history", help="Inspect private job history")
    commands.add_parser("candidate", help="Inspect the private candidate registry")
    args = cli.parse_args()
    if args.command == "dashboard":
        from dashboard_server import serve
        serve(args.data_dir, args.port, open_browser=not args.no_browser)
        return
    if args.command == "demo":
        root = args.out.resolve()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        report = prepare(connect(root/"demo.sqlite"),root)
        dashboard(report,root)
        print("Synthetic queue", report["new"], "new, gap", report["gap"], root/"index.html")
        return

    root, db, cipher, key = open_archive(args, cli)
    try:
        if args.command in {"configure", "search", "run", "resume"}:
            registry = require_resume(db, cipher)
        if args.command == "init":
            result = {"archive": str(root / "archive.sqlite"),
                      "resume_required": latest(db, cipher, "resume-registry") is None}
        elif args.command == "onboard":
            mapping = json.loads(args.mapping.read_text(encoding="utf-8")) if args.mapping else {
                "claims": [], "variants": {}, "review_questions": []}
            result = import_collection(db, key, args.resume, mapping, submit=True)
            result["next_step"] = "Review the résumé location, then configure your search preferences."
        elif args.command == "locate":
            result = resume_location(latest(db, cipher, "resume-registry"))
        elif args.command == "configure":
            manual = {field: getattr(args, field) for field in ("country", "country_code", "state", "city")
                      if getattr(args, field) is not None}
            if args.all_locations and manual:
                cli.error("Use either --all-locations or manual location fields.")
            region, location_source = configured_location(registry, manual, args.all_locations)
            if registry and location_source in {"missing", "conflicting"} and not args.location:
                cli.error("Résumé location is missing or conflicting. Run locate to review, set --country/--state/--city, or choose --all-locations.")
            config = live_search.profile(args.role, args.location, args.skill, args.board, args.exclude,
                                         region=region, feeds=args.source,
                                         include_remote=args.include_remote)
            if "adzuna" in args.source and not (region.get("country_code") and region.get("state")):
                cli.error("Adzuna requires a country code and state from your résumé or manual location fields.")
            with db:
                live_search.save_record(db, cipher, "search-profile", {"id": str(uuid.uuid4()), "config": config})
            result = {"configured_boards": len(config["boards"]), "sources": config["feeds"], "region": region,
                      "location_source": location_source}
        elif args.command == "search":
            saved = latest(db, cipher, "search-profile")
            if saved is None:
                cli.error("Run configure before searching.")
            config = saved["config"]
            config["excluded_employers"] += registry.get("profile_preferences", {}).get("excluded_employers", [])
            report = live_search.search(db, cipher, config)
            report_path = root / "search-results.html"
            live_search.dashboard(report, report_path)
            result = {"run_id": report["id"], "counts": report["counts"], "coverage": report["coverage"],
                      "assessment_counts": report.get("assessment_counts", {}),
                      "new_pursue": report.get("new_pursue", 0), "gap": report.get("gap", 10),
                      "report": str(report_path)}
        elif args.command in {"doctor", "metrics", "export"}:
            import archive_tools
            if args.command == "doctor":
                result = archive_tools.doctor(db, cipher, root)
            elif args.command == "metrics":
                result = archive_tools.metrics(db, cipher)
            else:
                result = archive_tools.export_history(db, cipher, args.out, args.format)
        elif args.command == "prepare":
            from resume_preparation import prepare as prepare_draft
            report = latest(db, cipher, "live-search") or {"jobs": []}
            url = canonical(args.url)
            job = next((job for job in report["jobs"] if job["url"] == url), None)
            if job is None:
                cli.error("Select a job from the latest search report.")
            result = prepare_draft(db, cipher, root, job, variant=args.variant, source=args.source)
        elif args.command in {"run", "resume", "status", "backup", "verify-backup", "restore-backup"}:
            import worker
            if args.command == "run":
                result = worker.run_prepare(db, cipher, root, timezone_name=args.timezone,
                                            scheduled_date=args.scheduled_date, supplementary=args.supplementary,
                                            dry_run=args.dry_run)
            elif args.command == "resume":
                result = worker.run_prepare(db, cipher, root, run_id=args.run_id)
            elif args.command == "status":
                result = worker.status(db, cipher, args.run_id)
            elif args.command == "backup":
                result = worker.backup(db, cipher, root, args.out)
            elif args.command == "verify-backup":
                result = worker.verify_backup(args.path, cipher)
            else:
                result = worker.restore_backup(args.path, cipher, args.out)
        elif args.command.startswith("form-"):
            import form_review
            if args.command == "form-preview":
                fields = json.loads(args.fields.read_text(encoding="utf-8")) if args.fields else {}
                result = form_review.preview(db, cipher, root, args.packet_id, fields, args.attach_resume)
            elif args.command == "form-approve":
                result = form_review.approve(db, cipher, root, args.review_id, args.review_hash)
            elif args.command == "form-revoke":
                result = form_review.revoke(db, cipher, args.approval_id)
            else:
                result = form_review.status(db, cipher, root, args.approval_id)
        elif args.command == "search-report":
            reports = live_search.all_records(db, cipher, "live-search")
            result = next((report for report in reversed(reports) if report["id"] == args.run_id), None) if args.run_id else (reports[-1] if reports else None)
            if result is None:
                cli.error("No matching search report.")
        elif args.command == "confirm-review":
            confirmations = {field: getattr(args, "confirm_" + field) for field in
                             ("employer_identity", "technical_fit", "practical_fit", "work_authorization", "risk_reviewed")}
            evidence_note = args.evidence_note_file.read_text(encoding="utf-8") if args.evidence_note_file else ""
            result = live_search.confirm_review(db, cipher, args.run_id, args.job_id,
                                                snapshot_hash=args.snapshot_hash, confirmations=confirmations,
                                                evidence_ids=args.evidence_id, evidence_note=evidence_note)
        elif args.command == "mark":
            with db:
                live_search.save_record(db, cipher, "job-status", {
                    "id": str(uuid.uuid4()), "url": canonical(args.url), "status": args.status, "created": now()})
            result = {"status": args.status}
        elif args.command == "history":
            result = latest(db, cipher, "career-tracker") or {"jobs": []}
            result["manual_status_events"] = live_search.all_records(db, cipher, "job-status")
        elif args.command == "import-career":
            result = import_career(db, key, args.directory, args.commit)
        elif args.command == "candidate":
            result = latest(db, cipher, "resume-registry")
            if result is None:
                cli.error("No candidate registry imported")
            result["resume_location"] = resume_location(result)
            result.pop("sources")
            result["career_bank"] = latest(db, cipher, "career-bank")
        elif args.command == "import-resumes":
            mapping = json.loads(args.mapping.read_text(encoding="utf-8")) if args.mapping else {
                "claims": [], "variants": {}, "review_questions": []}
            result = import_collection(db, key, args.directory, mapping, args.commit)
        else:
            with args.path.open("rb") as handle:
                result = ingest(db, args.kind, handle.read(12_000_001), key, args.commit)
        print(json.dumps(result, indent=2))
        if args.command in {"run", "resume"}:
            return result.get("exit_code", 0)
    finally:
        db.close()


def run_cli():
    try:
        exit_code = main()
        if exit_code:
            raise SystemExit(exit_code)
    except ResumeRequired as error:
        raise SystemExit(str(error)) from None
    except (ValueError, OSError, BadZipFile, InvalidToken, RuntimeError) as error:
        raise SystemExit("Job Hunter could not complete the operation. Check inputs, archive key and permissions.") from None


if __name__ == "__main__":
    run_cli()
