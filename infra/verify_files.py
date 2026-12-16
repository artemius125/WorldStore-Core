"""Verify all historical attachments offline before starting a restored API."""
import json

from ws import db, files


def verify_files():
    checked = missing = corrupt = 0
    with db.connect(admin=True) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        # Fail if the role would see a filtered subset of the restored history.
        conn.execute("SET LOCAL row_security = off")
        with conn.cursor(name="attachments") as rows:
            rows.execute("SELECT DISTINCT sha256 FROM ws_versions WHERE sha256 IS NOT NULL")
            for row in rows:
                digest = row["sha256"]
                path = files.path_for(digest)
                try:
                    if not files.matches(path, digest):
                        corrupt += 1
                except FileNotFoundError:
                    missing += 1
                except OSError:
                    raise RuntimeError("Unreadable attachment") from None
                checked += 1
    if missing or corrupt:
        raise RuntimeError(f"Attachments checked={checked} missing={missing} corrupt={corrupt}")
    return checked


if __name__ == "__main__":
    print(json.dumps({"verified_files": verify_files()}))
