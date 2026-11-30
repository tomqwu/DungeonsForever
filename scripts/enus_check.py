#!/usr/bin/env python3
"""English-client checks for DungeonsForever. Exit 1 if any check fails.

1. Every tracked Lua file compiles (luac -p or luajit -b, whichever is installed).
2. Every file a TOC lists exists.
3. Every Chinese string used as a locale key in code - L["..."], T("..."), tr("...") -
   has an entry in DungeonsForever/Locales/enUS.lua, and no enUS value contains Chinese.

Run from anywhere: python3 scripts/enus_check.py
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
CJK = re.compile(r'[㐀-鿿]')
ENTRY = re.compile(r'^L\["((?:[^"\\]|\\.)*)"\]\s*=\s*"((?:[^"\\]|\\.)*)"', re.M)
USE = re.compile(r'''\b(?:tr|T|L|ns\.L)\s*[\[\(]\s*(["'])((?:(?!\1)[^\\\n]|\\.)+)\1\s*[\]\),]''')


def tracked(pattern):
    out = subprocess.check_output(['git', '-C', str(ROOT), 'ls-files', '-z', '--', pattern])
    return [n for n in out.decode().split('\0') if n]


def compile_errors(files):
    luac = shutil.which('luac5.1') or shutil.which('luac')
    jit = shutil.which('luajit')
    if not luac and not jit:
        return ['no Lua compiler found (install lua5.1 or luajit)']
    errors = []
    for name in files:
        cmd = [luac, '-p', name] if luac else [jit, '-b', name, os.devnull]
        run = subprocess.run(cmd, cwd=ROOT, capture_output=True)
        if run.returncode != 0:
            message = (run.stderr or run.stdout).decode('utf-8', 'replace').strip().splitlines()
            errors.append(f'{name}: {message[0] if message else "failed to compile"}')
    return errors


def toc_errors():
    errors = []
    for toc in tracked('*.toc'):
        base = (ROOT / toc).parent
        for raw in (ROOT / toc).read_text(encoding='utf-8-sig').splitlines():
            line = re.sub(r'\s*\[.*$', '', raw.strip())
            if line and not line.startswith('#') and not (base / line.replace('\\', '/')).is_file():
                errors.append(f'{toc}: missing {line}')
    return errors


def locale_errors(files):
    text = (ROOT / 'DungeonsForever/Locales/enUS.lua').read_text(encoding='utf-8')
    entries = ENTRY.findall(text)
    have = {key for key, _ in entries}
    errors = [f'enUS value contains Chinese: {key}' for key, value in entries if CJK.search(value)]
    missing = {}
    for name in files:
        if '/Data/' in name or '/Locales/' in name or '/zhTW/' in name or name.endswith('ProfRanks.lua'):
            continue
        source = (ROOT / name).read_text(encoding='utf-8', errors='replace')
        for match in USE.finditer(source):
            key = match[2]
            if CJK.search(key) and key not in have:
                missing.setdefault(key, name)
    errors += [f'missing enUS key ({name}): {key}' for key, name in sorted(missing.items(), key=lambda kv: kv[1])]
    return errors


def main():
    lua = tracked('*.lua')
    failed = False
    for title, errors in (('Lua syntax', compile_errors(lua)), ('TOC files', toc_errors()), ('enUS locale', locale_errors(lua))):
        print(f'{title}: {"ok" if not errors else str(len(errors)) + " problem(s)"}')
        for error in errors:
            print(f'  {error}')
        failed = failed or bool(errors)
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
