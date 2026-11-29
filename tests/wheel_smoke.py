"""Verify an installed distribution can serve its UI and use a fresh local library."""
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from contract_reader import app


def main():
    with TemporaryDirectory() as folder:
        app.root = Path(folder)
        app.origin = "http://testserver"
        app.initialize_library()
        with TestClient(app.app, base_url=app.origin) as client:
            home = client.get("/")
            assert home.status_code == 200, home.text
            assert "Ask the contract" in home.text and "window.markdownit" in home.text
            assert "/* LOCAL_MARKDOWN_RENDERER */" not in home.text
            assert client.get("/library").status_code == 403
            client.headers["x-session"] = app.token
            created = client.post("/library", data={"pasted": "The term lasts one year."})
            created.raise_for_status()
            opened = client.get(f"/library/{created.json()}")
            opened.raise_for_status()
            assert opened.json()["pages"][0][0] == "The term lasts one year."
    print("Installed wheel served the UI and imported a contract.")


if __name__ == "__main__":
    main()
