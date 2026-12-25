import os
import shutil
import socket
import sys
import threading
import time
import webbrowser

frozen = getattr(sys, "frozen", False)
here = os.path.dirname(os.path.abspath(sys.executable if frozen else __file__))
os.chdir(here)  # data.db, keys.bin, secret.key, disposable.txt, and backups stay beside the EXE


def find_free_port(start: int = 5000, attempts: int = 30) -> int:
    for p in range(start, start + attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_and_open(url: str, port: int) -> None:
    for _ in range(60):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.connect(("127.0.0.1", port))
                webbrowser.open(url)
                return
            except OSError:
                time.sleep(0.25)


def main() -> None:
    if not os.path.exists("disposable.txt"):
        bundled = os.path.join(getattr(sys, "_MEIPASS", here), "disposable.txt")
        if os.path.exists(bundled):
            shutil.copy(bundled, "disposable.txt")

    if "--smoke-test" in sys.argv:
        from app import app

        client = app.test_client()
        r1 = client.get("/")
        r2 = client.get("/api/data")
        assert r1.status_code == 200, f"/ returned {r1.status_code}"
        assert r2.status_code == 200, f"/api/data returned {r2.status_code}"
        print("SMOKE_TEST_OK")
        return

    import features
    from app import app

    threading.Thread(target=features.backup_loop, daemon=True).start()
    preferred = int(os.environ.get("PORT", 5000))
    port = find_free_port(preferred)
    url = f"http://127.0.0.1:{port}"

    if not os.environ.get("NO_BROWSER"):
        threading.Thread(target=wait_and_open, args=(url, port), daemon=True).start()

    print("==============================================")
    print("  Email Intelligence - Portable Desktop App")
    print(f"  Open URL: {url}")
    print("  Ei window bondho korle app bondho hobe.")
    print("==============================================")
    app.run("127.0.0.1", port, threaded=True, use_reloader=False, debug=False)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nApp bondho kora hoyeche.")
    except Exception as e:
        print("Error:", e)
        if not os.environ.get("NO_BROWSER") and "--smoke-test" not in sys.argv:
            input("Enter chaple bondho hobe...")
        sys.exit(1)
