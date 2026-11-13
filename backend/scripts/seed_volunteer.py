"""Add a verified Blood Warriors volunteer account (or reset an existing one).

Volunteers cannot sign themselves up in the app: only accounts created with this script
can open the volunteer screens (triage, request database, donor replies).

Usage, from the project folder:
    backend\\.venv\\Scripts\\python backend\\scripts\\seed_volunteer.py --name "Asha Rao" --email asha@bloodwarriors.in --phone 9876543210

The password is asked for without showing it (or pass --password for scripts).
Needs DATABASE_URL in backend/.env.
"""

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from auth import upsert_volunteer  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--name", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--phone", required=True)
    parser.add_argument("--city", default="")
    parser.add_argument("--password", help="omit to be asked for it")
    args = parser.parse_args()

    password = args.password or getpass.getpass("Password for the volunteer (8+ characters): ")
    if len(password) < 8:
        sys.exit("The password must be at least 8 characters.")

    user = upsert_volunteer(args.name, args.email, args.phone, password, args.city)
    print(f"Volunteer account ready: {user['name']} <{user['email']}> (id {user['id']}).")
    print("They can now sign in on the app's first page with this email and password.")


if __name__ == "__main__":
    main()
