"""
Disk Cleanup Assistant (Ollama edition)
========================================
Scans common junk locations on Windows, uses a local Ollama model to identify
what each folder belongs to, then lets you delete it right from the terminal.
100% local — nothing leaves your machine.

Requirements:
    1. Install Ollama from https://ollama.com
    2. Pull a model:  ollama pull llama3.2
    3. pip install ollama

Usage:
    python disk_cleaner.py

Ollama must be running before you start. If it stopped, run: ollama serve
"""

import os
import sys
import shutil
import subprocess
import ollama

# ── Config ─────────────────────────────────────────────────────────────────────

# Change this to whatever model you have pulled locally.
# Check what you have with: ollama list
OLLAMA_MODEL = "llama3.2"

# Minimum folder size in MB to bother showing. Raise to 200+ to skip small stuff.
MIN_SIZE_MB = 50

# Folder names that are NEVER touched no matter what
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

# ── Ollama ─────────────────────────────────────────────────────────────────────

def check_ollama() -> bool:
    """Return True if Ollama is running and the chosen model is available."""
    try:
        models = ollama.list()  # raises if Ollama isn't running
        available = [m.model for m in models.models]
        base = OLLAMA_MODEL.split(":")[0]
        return any(base in m for m in available)
    except Exception:
        return False


def identify_folder(folder_name: str, folder_path: str) -> str:
    """Ask the local model what this folder is in plain English."""
    prompt = (
        f'A Windows folder called "{folder_name}" was found at "{folder_path}". '
        "In 1-2 plain English sentences: what program or game does this belong to, "
        "what does it do, and is it safe to delete if that program is uninstalled? "
        "Be specific and mention the actual app or game name if you recognise it. "
        "If it looks like a pirated or cracked game leftover, say so plainly. "
        "Reply with the 1-2 sentences only — no preamble, no lists."
    )
    try:
        response = ollama.chat(
            model=OLLAMA_MODEL,
            messages=[{"role": "user", "content": prompt}],
        )
        return response.message.content.strip()
    except ollama.ResponseError as e:
        return f"[!] Ollama error: {e.error}"
    except Exception as e:
        return f"[!] Unexpected error: {e}"

# ── Disk scanning ──────────────────────────────────────────────────────────────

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


def is_blacklisted(folder_name: str) -> bool:
    name = folder_name.lower()
    return any(blocked in name for blocked in SYSTEM_BLACKLIST)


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
                    subprocess.run(["reg", "delete", line, "/f"],
                                   capture_output=True, timeout=5)
                    print(f"  [registry] Removed: {line}")
                    deleted_any = True
        except Exception:
            pass

    if not deleted_any:
        print("  [registry] No matching registry keys found.")

# ── Helpers ────────────────────────────────────────────────────────────────────

def format_size(mb: float) -> str:
    if mb >= 1024:
        return f"{mb / 1024:.1f} GB"
    return f"{mb:.0f} MB"


def prompt_yes_no(question: str) -> bool:
    while True:
        ans = input(f"{question} [y/n]: ").strip().lower()
        if ans in ("y", "yes"):
            return True
        if ans in ("n", "no"):
            return False
        print("  Please type y or n.")

# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    print("\n" + "=" * 60)
    print("  Disk Cleanup Assistant  —  local Ollama edition")
    print("=" * 60)

    print(f"  Checking Ollama ({OLLAMA_MODEL})...", end="", flush=True)
    if not check_ollama():
        print("\n\n[!] Ollama is not running or the model is not pulled.")
        print("    Start Ollama  :  ollama serve")
        print(f"    Pull model    :  ollama pull {OLLAMA_MODEL}\n")
        sys.exit(1)
    print(" ready.\n")

    print(f"  Scanning for folders larger than {MIN_SIZE_MB} MB...")
    print("  This may take a minute.\n")

    folders = collect_folders()

    if not folders:
        print("  Nothing found above the size threshold. You're clean!")
        return

    total_mb = sum(f["size_mb"] for f in folders)
    print(f"  Found {len(folders)} folders  ({format_size(total_mb)} total)\n")
    print("-" * 60)

    freed_mb = 0
    skipped  = 0

    for i, folder in enumerate(folders, 1):
        print(f"\n[{i}/{len(folders)}]  {folder['name']}")
        print(f"  Path : {folder['path']}")
        print(f"  Size : {format_size(folder['size_mb'])}")
        print(f"  Identifying...", end="", flush=True)

        description = identify_folder(folder["name"], folder["path"])
        print(f"\r  Info : {description}          ")

        keep = prompt_yes_no("\n  Keep this folder?")

        if not keep:
            also_reg = prompt_yes_no("  Also remove related registry entries?")
            print(f"  Deleting {folder['path']} ...")
            try:
                shutil.rmtree(folder["path"])
                freed_mb += folder["size_mb"]
                print("  Deleted.")
            except PermissionError:
                print("  [!] Permission denied — run this script as Administrator.")
            except Exception as e:
                print(f"  [!] Could not delete: {e}")

            if also_reg:
                delete_registry_keys(folder["name"])
        else:
            skipped += 1
            print("  Kept.")

        print("-" * 60)

    print(f"\n  Done.")
    print(f"  Freed   : {format_size(freed_mb)}")
    print(f"  Kept    : {skipped} folder(s)")
    print(f"  Scanned : {len(folders)} folder(s) total\n")


if __name__ == "__main__":
    main()