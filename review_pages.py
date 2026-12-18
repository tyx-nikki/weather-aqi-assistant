"""Render project pages in a temporary Chrome test profile. Only uses local Flask URLs."""
from pathlib import Path
import os
import subprocess
import tempfile
import threading

from werkzeug.serving import make_server
from app import app


def main():
    folder = Path(__file__).resolve().parent/"data"/"page-check"
    folder.mkdir(parents=True, exist_ok=True)
    browser = next((Path.home()/".cache/puppeteer/chrome-headless-shell").rglob("chrome-headless-shell.exe"), None)
    if browser is None:
        browser = Path(os.environ.get("PROGRAMFILES", "C:/Program Files"))/"Google/Chrome/Application/chrome.exe"
    if not browser.is_file():
        raise SystemExit("请先安装 Chrome")
    server = make_server("127.0.0.1",0,app,threaded=True)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        for path,name,width,height in [("/","home",1280,940), ("/lab","lab",1280,1350),
                                       ("/lab?demo=1","mobile",390,1080),("/lab#ask","ask",1100,760)]:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                command = [str(browser),"--headless","--disable-gpu","--no-first-run","--disable-background-networking",
                           "--user-data-dir="+tmp,"--virtual-time-budget=5000",f"--window-size={width},{height}",
                           "--screenshot="+str(folder/(name+".png")),f"http://127.0.0.1:{server.server_port}"+path]
                try:
                    subprocess.run(command,timeout=25,check=True)
                except (subprocess.SubprocessError,OSError) as exc:
                    print(name,type(exc).__name__)
                    break
    finally:
        server.shutdown()
        server.server_close()
    print(folder)


if __name__=="__main__":
    main()
