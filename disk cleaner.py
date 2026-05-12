"""
Disk Cleanup Assistant (Ollama edition)
========================================
Scans common junk locations on Windows, sends all folder paths to a local
Ollama model for batch classification, then walks you through only the
folders it flagged as safe to delete — one confirmation at a time.

Flow:
    1. Scan  — finds all folders above MIN_SIZE_MB
    2. Classify — sends all paths to the model at once, gets back:
                    safe_to_delete | needed_by_system | dont_know
    3. Review  — for each "safe_to_delete" folder the model prints a plain
                  English description and asks yes/no
    4. Summary — lists "dont_know" folders so you can investigate manually

Requirements:
    1. Install Ollama  : https://ollama.com
    2. Pull a model    : ollama pull llama3.2
    3. pip install ollama

Usage:
    Open Anaconda Prompt as Administrator, then:
        conda activate yourenv
        python disk_cleaner.py

    Ollama must already be running. If it stopped: ollama serve
"""

import os
import sys
import json
import shutil
import subprocess
import re
import ollama

# ── Config ─────────────────────────────────────────────────────────────────────

OLLAMA_MODEL = "llama3.2:3b"   # change to any model you have: ollama list

# Minimum folder size in MB to include in the scan.
MIN_SIZE_MB = 50

# Folder name substrings that are never scanned under any circumstances.
SYSTEM_BLACKLIST = {
    "windows", "system32", "syswow64", "winsxs", "servicing",
    "microsoft", "windowsapps", "windowspowershell",
    "internet explorer", "common files",
    "python", "python3", "python310", "python311", "python312",
    "node", "nodejs", "git", "vscode", "visual studio code",
}

# Locations to scan
SCAN_PATHS = [
    os.path.expandvars(r"%APPDATA%"),
    os.path.expandvars(r"%LOCALAPPDATA%"),
    os.path.expandvars(r"%PROGRAMFILES%"),
    os.path.expandvars(r"%PROGRAMFILES(X86)%"),
    r"C:\Games",
    r"C:\GOG Games",
    r"C:\Riot Games",
    r"C:\Ubisoft",
    r"C:\EA Games",
    os.path.expandvars(r"%PROGRAMFILES%\Steam\steamapps"),
    os.path.expandvars(r"%PROGRAMFILES(X86)%\Steam\steamapps"),
]

# ── Ollama helpers ─────────────────────────────────────────────────────────────

def check_ollama() -> bool:
    try:
        models    = ollama.list()
        available = [m.model for m in models.models]
        base      = OLLAMA_MODEL.split(":")[0]
        return any(base in m for m in available)
    except Exception:
        return False


def classify_folders(folders: list) -> list:
    """
    Send all folder paths to the model in one shot.
    Returns a list of dicts, one per folder:
        {
            "path":        "...",
            "category":    "safe_to_delete" | "needed_by_system" | "dont_know",
            "description": "Plain English explanation and recommendation."
        }
    """

    # Build a compact folder list for the prompt
    folder_lines = "\n".join(
        f'{i+1}. path="{f["path"]}"  size={format_size(f["size_mb"])}'
        for i, f in enumerate(folders)
    )

    prompt = f"""You are a Windows disk cleanup assistant. I will give you a list of folders found on a Windows PC. For each folder, classify it and write a plain-English description.

FOLDERS:
{folder_lines}

INSTRUCTIONS:
For every folder return a JSON object with exactly these fields:
- "path": the exact path string from the input
- "category": one of exactly these three strings:
    "safe_to_delete"    — leftover data, caches, old installs, or orphaned config that can be removed
    "needed_by_system"  — actively used by Windows or a running application, do not touch
    "dont_know"         — genuinely uncertain, needs manual investigation
- "description": 2-3 natural sentences written directly to the user. Use "you" and "your".
    Cover: what the folder belongs to, what it contains, why it is or isn't safe to delete.
    If it's safe, explain the consequence of deleting (e.g. cache rebuilds, profile resets, etc.).
    If you recognise a game or app, name it specifically.
    If it looks like a pirated or cracked game (CODEX, SKIDROW, scene group names, crack files), say so.

Return ONLY a valid JSON array of objects — one object per folder, in the same order as the input.
No preamble, no explanation, no markdown fences. Just the raw JSON array.

Example format:
[
  {{
    "path": "C:\\\\Users\\\\example\\\\AppData\\\\Local\\\\SomeApp",
    "category": "safe_to_delete",
    "description": "This folder belongs to SomeApp and contains cached data from your last session. It is safe to delete — SomeApp will recreate it automatically the next time it runs."
  }}
]"""

    try:
        response = ollama.chat(
            model=OLLAMA_MODEL,
            messages=[{"role": "user", "content": prompt}],
            options={"temperature": 0},   # deterministic output for JSON
        )
        raw = response.message.content.strip()

        # Strip markdown fences if the model adds them despite instructions
        raw = re.sub(r"^```[a-z]*\n?", "", raw, flags=re.MULTILINE)
        raw = re.sub(r"\n?```$", "", raw, flags=re.MULTILINE)
        raw = raw.strip()

        parsed = json.loads(raw)

        # Validate and patch any missing fields so the rest of the script never crashes
        valid_categories = {"safe_to_delete", "needed_by_system", "dont_know"}
        for item in parsed:
            if "path" not in item:
                item["path"] = ""
            if item.get("category") not in valid_categories:
                item["category"] = "dont_know"
            if "description" not in item:
                item["description"] = "No description provided by the model."

        return parsed

    except json.JSONDecodeError as e:
        print(f"\n[!] Model returned invalid JSON: {e}")
        print("    Raw response snippet:")
        print("   ", raw[:500])
        print("\n    Falling back — marking all folders as dont_know.\n")
        return [
            {
                "path":        f["path"],
                "category":    "dont_know",
                "description": "Classification failed due to a JSON parse error.",
            }
            for f in folders
        ]
    except ollama.ResponseError as e:
        print(f"\n[!] Ollama error during classification: {e.error}")
        sys.exit(1)

# ── Disk helpers ───────────────────────────────────────────────────────────────

def get_folder_size_mb(path: str) -> float:
    total = 0
    try:
        for dirpath, _, filenames in os.walk(path):
            for f in filenames:
                fp = os.path.join(dirpath, f)
                try:
                    total += os.path.getsize(fp)
                except (OSError, PermissionError):
                    pass
    except (OSError, PermissionError):
        pass
    return total / (1024 * 1024)


def format_size(mb: float) -> str:
    if mb >= 1024:
        return f"{mb / 1024:.1f} GB"
    return f"{mb:.0f} MB"


def is_blacklisted(name: str) -> bool:
    n = name.lower()
    return any(blocked in n for blocked in SYSTEM_BLACKLIST)


def collect_folders() -> list:
    found = []
    seen  = set()

    for base in SCAN_PATHS:
        if not os.path.isdir(base):
            continue
        try:
            entries = list(os.scandir(base))
        except PermissionError:
            continue

        for entry in entries:
            if not entry.is_dir(follow_symlinks=False):
                continue
            if is_blacklisted(entry.name):
                continue
            real = os.path.realpath(entry.path)
            if real in seen:
                continue
            seen.add(real)

            size_mb = get_folder_size_mb(entry.path)
            if size_mb >= MIN_SIZE_MB:
                found.append({
                    "path":    entry.path,
                    "name":    entry.name,
                    "size_mb": size_mb,
                })

    found.sort(key=lambda x: x["size_mb"], reverse=True)
    return found

# ── Registry cleanup ───────────────────────────────────────────────────────────

def delete_registry_keys(folder_name: str):
    reg_paths = [
        r"HKCU\Software",
        r"HKLM\SOFTWARE",
        r"HKLM\SOFTWARE\WOW6432Node",
        r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall",
        r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
    ]
    name_lower  = folder_name.lower()
    deleted_any = False

    for reg_path in reg_paths:
        try:
            result = subprocess.run(
                ["reg", "query", reg_path, "/f", folder_name, "/k"],
                capture_output=True, text=True, timeout=5,
            )
            for line in result.stdout.splitlines():
                line = line.strip()
                if name_lower in line.lower() and line.startswith("HK"):
                    subprocess.run(
                        ["reg", "delete", line, "/f"],
                        capture_output=True, timeout=5,
                    )
                    print(f"  [registry] Removed: {line}")
                    deleted_any = True
        except Exception:
            pass

    if not deleted_any:
        print("  [registry] No matching registry keys found.")

# ── Prompt helpers ─────────────────────────────────────────────────────────────

def prompt_yes_no(question: str) -> bool:
    while True:
        ans = input(f"  {question} [y/n]: ").strip().lower()
        if ans in ("y", "yes"):
            return True
        if ans in ("n", "no"):
            return False
        print("  Please type y or n.")

# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    print("\n" + "=" * 62)
    print("  Disk Cleanup Assistant  —  Ollama edition")
    print("=" * 62)

    # Ollama check
    print(f"  Checking Ollama ({OLLAMA_MODEL})...", end="", flush=True)
    if not check_ollama():
        print("\n\n[!] Ollama is not running or the model is not pulled.")
        print(f"    Start Ollama : ollama serve")
        print(f"    Pull model   : ollama pull {OLLAMA_MODEL}\n")
        sys.exit(1)
    print(" ready.\n")

    # ── Step 1: Scan ──────────────────────────────────────────────────────────
    print(f"  Scanning for folders larger than {MIN_SIZE_MB} MB ...")
    print("  This may take a moment on large drives.\n")
    folders = collect_folders()

    if not folders:
        print("  Nothing found above the size threshold. You're clean!")
        return

    total_mb = sum(f["size_mb"] for f in folders)
    print(f"  Found {len(folders)} folder(s)  ({format_size(total_mb)} total)\n")

    # ── Step 2: Classify ─────────────────────────────────────────────────────
    print("  Sending all paths to the model for classification...")
    print("  (This is one request — may take 30-60 seconds depending on your hardware)\n")

    size_lookup = {f["path"]: f["size_mb"] for f in folders}
    classified  = classify_folders(folders)

    safe    = [c for c in classified if c["category"] == "safe_to_delete"]
    system  = [c for c in classified if c["category"] == "needed_by_system"]
    unknown = [c for c in classified if c["category"] == "dont_know"]

    print(f"  Classification complete:")
    print(f"    Safe to delete  : {len(safe)}")
    print(f"    Needed by system: {len(system)}  (will be skipped)")
    print(f"    Don't know      : {len(unknown)}  (listed at the end)\n")

    if not safe:
        print("  No folders were flagged as safe to delete.")
    else:
        # ── Step 3: Review safe folders one by one ────────────────────────────
        print("=" * 62)
        print("  REVIEW — safe to delete")
        print("=" * 62)

        freed_mb   = 0.0
        deleted    = 0
        kept       = 0

        for i, item in enumerate(safe, 1):
            path    = item["path"]
            size_mb = size_lookup.get(path, 0)
            name    = os.path.basename(path)

            print(f"\n  [{i}/{len(safe)}]")
            print(f"  Path : {path}")
            print(f"  Size : {format_size(size_mb)}")
            print()

            # Print the description wrapped at ~58 chars for readability
            words    = item["description"].split()
            line     = "  "
            for word in words:
                if len(line) + len(word) + 1 > 60:
                    print(line)
                    line = "  " + word + " "
                else:
                    line += word + " "
            if line.strip():
                print(line)

            print()
            delete_it = prompt_yes_no("Delete this folder?")

            if delete_it:
                also_reg = prompt_yes_no("Also remove related registry entries?")
                print(f"  Deleting {path} ...")
                try:
                    shutil.rmtree(path)
                    freed_mb += size_mb
                    deleted  += 1
                    print("  Deleted.\n")
                except PermissionError:
                    print("  [!] Permission denied — make sure you ran as Administrator.\n")
                except Exception as e:
                    print(f"  [!] Could not delete: {e}\n")

                if also_reg:
                    delete_registry_keys(name)
            else:
                kept += 1
                print("  Kept.\n")

            print("-" * 62)

        print(f"\n  Review complete.")
        print(f"  Deleted : {deleted} folder(s)  —  {format_size(freed_mb)} freed")
        print(f"  Kept    : {kept} folder(s)")

    # ── Step 4: Don't know list ───────────────────────────────────────────────
    if unknown:
        print(f"\n{'=' * 62}")
        print("  DON'T KNOW — investigate these manually")
        print(f"{'=' * 62}")
        print("  The model wasn't confident about these. Open them in")
        print("  File Explorer and decide for yourself.\n")
        for item in unknown:
            path    = item["path"]
            size_mb = size_lookup.get(path, 0)
            print(f"  {format_size(size_mb):>8}  {path}")
        print()

    # ── Step 5: System folders skipped ───────────────────────────────────────
    if system:
        print(f"\n{'=' * 62}")
        print("  SKIPPED — needed by system")
        print(f"{'=' * 62}")
        for item in system:
            path    = item["path"]
            size_mb = size_lookup.get(path, 0)
            print(f"  {format_size(size_mb):>8}  {path}")
        print()

    print("  All done.\n")


if __name__ == "__main__":
    main()