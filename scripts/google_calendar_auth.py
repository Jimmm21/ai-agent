#!/usr/bin/env python3
"""
One-time script to get a Google refresh token (OAuth 2.0) for Calendar and Gmail.
Run this, log in with your Google account in the browser, then copy the refresh token to .env.

Enables: Google Calendar (list/add/update/delete) and Gmail (send).

Usage:
  python scripts/google_calendar_auth.py "C:/Users/User/Downloads/client_secret_....json"

Or set GOOGLE_CLIENT_SECRET_PATH env var and run:
  python scripts/google_calendar_auth.py
"""

import json
import sys
import os

# Run from project root so .env and paths resolve
_project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(_project_root)
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_project_root, ".env"))
except ImportError:
    pass


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.getenv("GOOGLE_CLIENT_SECRET_PATH", "").strip()
    if not path or not os.path.isfile(path):
        print("Usage: python scripts/google_calendar_auth.py <path_to_client_secret.json>")
        print("Or set GOOGLE_CLIENT_SECRET_PATH and run without args.")
        sys.exit(1)

    print("If you get redirect_uri_mismatch: In Google Cloud Console -> APIs & Services -> Credentials")
    print("-> your OAuth 2.0 Client -> Authorized redirect URIs -> add: http://localhost:8080/")
    print("Enable Gmail API in APIs & Services -> Library if you want to send emails.")
    print()

    from google_auth_oauthlib.flow import InstalledAppFlow

    scopes = [
        "https://www.googleapis.com/auth/calendar",
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/gmail.modify",
    ]
    flow = InstalledAppFlow.from_client_secrets_file(path, scopes)
    # Fixed port so you can add this exact redirect URI in Google Cloud Console
    # prompt='consent' forces the consent screen so Google returns a refresh token (even on re-auth)
    creds = flow.run_local_server(port=8080, prompt="consent")

    print("\n--- Add this to your .env ---")
    print(f"GOOGLE_CLIENT_SECRET_PATH={os.path.abspath(path)}")
    print(f"GOOGLE_REFRESH_TOKEN={creds.refresh_token}")
    print("GOOGLE_CALENDAR_ID=primary")
    print("GOOGLE_CALENDAR_TIMEZONE=Asia/Manila")
    print("---\n")


if __name__ == "__main__":
    main()
