EMAIL INTELLIGENCE — WINDOWS PORTABLE EXE BUILD
================================================

GOAL
----
Single Windows x64 file: EmailIntelligence.exe
No Python or extra software installation needed on the target PC.
Just double-click EmailIntelligence.exe — it starts locally on 127.0.0.1
and opens the complete dashboard in your default browser.

WHAT WAS FIXED IN THIS PACKAGE
------------------------------
1. Added the missing templates/index.html (full offline dashboard, zero CDN needed).
2. Fixed Flask template_folder resolution for PyInstaller --onefile (_MEIPASS).
3. Fixed port detection in launcher.py (uses socket bind instead of connect).
4. Browser now opens only AFTER the local server is actually ready.
5. Disabled Flask auto-reloader and enabled threaded=True inside the EXE.
6. Added automatic disposable.txt recovery if deleted beside the EXE.
7. Closed openpyxl Excel workbooks properly to prevent Windows file locks.
8. Added empty-file and invalid-input guards across API routes.
9. Added EmailIntelligence.spec with all hidden imports for dns, cryptography, pypdf, openpyxl.
10. Added .github/workflows/build.yml with automatic --smoke-test verification.
11. Added build_exe.bat for one-click local Windows builds.

OPTION A: BUILD ON GITHUB (NO PYTHON NEEDED ON YOUR PC!)
--------------------------------------------------------
1. Extract this ZIP on your PC.
2. Create a NEW private repository on GitHub.
3. Upload the CONTENTS of this extracted folder to the repository root.
   Important: .github/workflows/build.yml must be at the repository root.
4. Open the repository's "Actions" tab.
5. Select "Build Windows EXE" and click "Run workflow".
6. Wait for the green checkmark (usually ~2-3 minutes).
7. Open that run, scroll to Artifacts, and download "EmailIntelligence-Windows-x64".
8. Extract the ZIP. Put EmailIntelligence.exe in its own folder and double-click it!

OPTION B: BUILD LOCALLY ON A WINDOWS PC
---------------------------------------
1. Extract this ZIP.
2. Double-click build_exe.bat (requires Python 3.11+ only on the build PC).
3. Take dist\EmailIntelligence.exe — copy it to ANY Windows PC and double-click it!

BANGLISH GUIDE
--------------
- GitHub-e private repo khule ei folder-er sob file upload korun (.github folder shoho).
- Actions tab -> "Build Windows EXE" -> "Run workflow".
- Green tick asle Artifacts theke "EmailIntelligence-Windows-x64" download korun.
- ZIP extract kore EmailIntelligence.exe notun folder-e rakhun ebong double-click korun.
- Target PC-te kono kichu install korte hobe na!

USING THE APP
-------------
- A browser tab opens automatically.
- Keep the black console window open while using the app.
- Close the console window to stop the app.
- Data files created beside the EXE: data.db, secret.key, keys.bin, disposable.txt, backups/.
- Back up that whole folder to move your data to another PC.
- Do NOT upload data.db, secret.key, keys.bin, or backups/ to GitHub.
