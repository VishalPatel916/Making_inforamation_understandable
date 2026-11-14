"""Copy blood requests, donor alerts, replies and status history from data/*.csv into the
Neon database (DATABASE_URL in backend/.env).

The server already does this by itself the first time it finds the database empty. Run
this by hand when your laptop has requests that are not in the shared database yet.
Rows whose ID already exists in the database are skipped, so it is safe to run twice;
note that a local request numbered like an existing one (e.g. two different REQ-10104)
is skipped too, and the script lists those.

Usage, from the project folder:
    backend\\.venv\\Scripts\\python backend\\scripts\\import_csv_to_db.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db  # noqa: E402
import migrate  # noqa: E402
from blood_service import read_request_rows  # noqa: E402


def main() -> None:
    if not db.enabled():
        sys.exit("DATABASE_URL is not set in backend/.env, so there is no database to copy into.")
    before = {r["Request_ID"]: r for r in read_request_rows()}
    paths = migrate._paths()
    local = migrate._read(paths["requests"], "Request_ID")
    counts = migrate.import_csv(paths)
    after = {r["Request_ID"] for r in read_request_rows()}
    clashes = [r["Request_ID"] for r in local
               if r["Request_ID"] in before
               and (before[r["Request_ID"]]["Hospital_Name"], before[r["Request_ID"]]["Required_By_Date"])
               != (r.get("Hospital_Name", ""), r.get("Required_By_Date", ""))]
    print(f"Read from {counts['source']}: {counts['requests']} requests, {counts['responses']} replies, "
          f"{counts['notifications']} alerts, {counts['status']} status rows.")
    print(f"Requests in the database: {len(before)} before, {len(after)} now.")
    if clashes:
        print("These local requests have the same ID as a different request already in the "
              "database and were NOT copied (re-enter them in the app):", ", ".join(clashes))


if __name__ == "__main__":
    main()
