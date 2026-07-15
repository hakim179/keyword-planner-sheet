from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

CLIENT_SECRET_FILE = Path("oauth-client.json")

SCOPES = [
    "https://www.googleapis.com/auth/adwords"
]


def main():
    if not CLIENT_SECRET_FILE.exists():
        print("Missing oauth-client.json in the project folder.")
        return

    flow = InstalledAppFlow.from_client_secrets_file(
        str(CLIENT_SECRET_FILE),
        scopes=SCOPES
    )

    credentials = flow.run_local_server(
        port=0,
        prompt="consent",
        access_type="offline"
    )

    print("\n==============================")
    print("REFRESH TOKEN:")
    print("==============================")
    print(credentials.refresh_token)
    print("==============================\n")
    print("Copy this refresh token into google-ads.yaml")


if __name__ == "__main__":
    main()
