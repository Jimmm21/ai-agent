#!/usr/bin/env python3
"""
Test Gmail send. Run from project root with .env loaded.
  python scripts/test_gmail_send.py
  python scripts/test_gmail_send.py your@email.com "Test subject" "Test body"
"""

import os
import sys

_project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(_project_root)
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_project_root, ".env"))
except ImportError:
    pass

# Ensure client_secret is reachable (Docker uses /app/client_secret.json; locally use .env path or ./client_secret.json)
client_path = os.getenv("GOOGLE_CLIENT_SECRET_PATH", "").strip()
if not client_path or not os.path.isfile(client_path):
    alt = os.path.join(_project_root, "client_secret.json")
    if os.path.isfile(alt):
        os.environ["GOOGLE_CLIENT_SECRET_PATH"] = alt

def main():
    to = sys.argv[1] if len(sys.argv) > 1 else os.getenv("TEST_EMAIL", "your@email.com")
    subject = sys.argv[2] if len(sys.argv) > 2 else "Test from ai-agents-lite"
    body = sys.argv[3] if len(sys.argv) > 3 else "This is a test email."

    print("Testing Gmail send...")
    print(f"  GOOGLE_CLIENT_SECRET_PATH: {os.getenv('GOOGLE_CLIENT_SECRET_PATH', '(not set)')}")
    print(f"  GOOGLE_REFRESH_TOKEN: {'(set)' if os.getenv('GOOGLE_REFRESH_TOKEN') else '(NOT SET)'}")
    print(f"  To: {to}")
    print()

    from app.tools.email import send_email
    result = send_email(to=to, subject=subject, body=body)
    print(result)
    return 0 if "sent" in result.lower() else 1

if __name__ == "__main__":
    sys.exit(main())
