#!/usr/bin/env python3
"""Publish a tagged English build of DungeonsForever to CurseForge (official WoW upload API).

Adapted from wow_forever_weakaura's scripts/curseforge.py: dry-run first, the game
version derived from the TOC interface and matched by exact name, no retry of the
non-idempotent upload, and an upload receipt stored on the GitHub release so a rerun
never uploads twice.

The CurseForge ZIP holds only the addon folders (everything with a .toc at the repo
root); CI files and scripts stay out of Interface/AddOns.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
import zipfile

API = 'https://wow.curseforge.com/api'
NAME = 'DungeonsForever'
DISPLAY = 'DungeonsForever (English)'
PROJECT_ID = '1842319'
MAIN = 'DungeonsForever'
# vX.Y.Z-en.N: upstream version X.Y.Z, English build N.
TAG = re.compile(r'v(\d+\.\d+\.\d+)-en\.(\d+)')
ZIP_DATE = (2026, 1, 1, 0, 0, 0)  # fixed entry timestamp, so equal input gives equal bytes
ROOT = Path(__file__).resolve().parent.parent


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # Never forward the API token to a redirect destination.


def api_request(path, token, data=None, content_type=None):
    headers = {'X-Api-Token': token, 'Accept': 'application/json',
               'User-Agent': 'DungeonsForever-English-release/1.0'}
    if content_type:
        headers['Content-Type'] = content_type
    request = urllib.request.Request(API + path, data=data, headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=180) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f'CurseForge API returned HTTP {error.code}; check the token, project and game version.') from None
    except (urllib.error.URLError, TimeoutError):
        raise RuntimeError('CurseForge connection failed. If an upload had started, check the project Files before retrying.') from None


def check_tag(tag):
    match = TAG.fullmatch(tag or '')
    if not match:
        raise ValueError('Release tag must have the form vX.Y.Z-en.N')
    return match[1], int(match[2])


def addon_folders(root=ROOT):
    """Top-level folders that are addons: they contain <folder>/<folder>.toc."""
    return sorted(p.name for p in root.iterdir() if p.is_dir() and (p / f'{p.name}.toc').is_file())


def game_version_name(toc_text):
    """The Forever 1.60.x client version from a multi-interface TOC line, e.g. 16001 -> 1.60.1."""
    line = re.search(r'^## Interface:\s*([\d,\s]+)$', toc_text, re.M)
    values = [int(v) for v in re.findall(r'\d+', line[1])] if line else []
    forever = [v for v in values if v // 10000 == 1 and (v % 10000) // 100 == 60]
    if len(forever) != 1:
        raise ValueError('The main TOC must list exactly one Forever 1.60 interface')
    value = forever[0]
    return f'{value // 10000}.{(value % 10000) // 100}.{value % 100}'


def build_archive(tag, target, root=ROOT):
    """Zip the addon folders as git tracks them; return the CurseForge game version name."""
    upstream, _ = check_tag(tag)
    folders = addon_folders(root)
    if MAIN not in folders:
        raise ValueError(f'{MAIN}/{MAIN}.toc not found')
    toc = (root / MAIN / f'{MAIN}.toc').read_text(encoding='utf-8-sig')
    found = re.search(r'^## Version:\s*(\d+\.\d+\.\d+)\s*$', toc.replace('\r', ''), re.M)
    if not found or found[1] != upstream:
        raise ValueError(f'TOC version {found[1] if found else "?"} does not match tag {tag}')
    tracked = subprocess.check_output(['git', '-C', str(root), 'ls-files', '-z', '--', *folders])
    names = sorted(n for n in tracked.decode().split('\0') if n)
    if not names or any('..' in n.split('/') for n in names):
        raise ValueError('No clean addon files to package')
    with zipfile.ZipFile(target, 'w') as out:
        for name in names:
            info = zipfile.ZipInfo(name, date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            out.writestr(info, (root / name).read_bytes(), compresslevel=9)
    return game_version_name(toc.replace('\r', ''))


def select_version(versions, name):
    matches = [v for v in versions if v.get('name') == name]
    if len(matches) != 1 or not isinstance(matches[0].get('id'), int):
        raise ValueError(f'CurseForge must expose exactly one game version named {name}; found {len(matches)}. Refusing to label this as another WoW version.')
    return matches[0]['id']


def multipart(metadata, archive):
    boundary = 'DungeonsForever' + uuid.uuid4().hex
    data = (f'--{boundary}\r\nContent-Disposition: form-data; name="metadata"\r\n'
            'Content-Type: application/json\r\n\r\n').encode()
    data += json.dumps(metadata).encode() + b'\r\n'
    data += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
             f'filename="{archive.name}"\r\nContent-Type: application/zip\r\n\r\n').encode()
    data += archive.read_bytes() + f'\r\n--{boundary}--\r\n'.encode()
    return data, f'multipart/form-data; boundary={boundary}'


def upload_metadata(changelog, label, version_id, release_type):
    return {'changelog': changelog, 'changelogType': 'markdown',
            'displayName': f'{DISPLAY} {label}', 'gameVersions': [version_id], 'releaseType': release_type}


def gh(*args):
    return subprocess.check_output(['gh', *args], text=True)


def summary(text):
    path = os.environ.get('GITHUB_STEP_SUMMARY')
    if path:
        with open(path, 'a') as handle:
            handle.write(text + '\n')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--tag', required=True)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--release-type', default='release', choices=('release', 'beta', 'alpha'))
    args = parser.parse_args()
    upstream, build = check_tag(args.tag)
    label = f'{upstream}-en.{build}'
    token = os.environ.get('CURSE_FORGE', '')
    project = os.environ.get('CURSEFORGE_PROJECT_ID', '')
    if not token:
        raise ValueError('Missing GitHub Actions secret CURSE_FORGE (a CurseForge API token) in the curseforge environment')
    if project != PROJECT_ID:
        raise ValueError(f'Set environment variable CURSEFORGE_PROJECT_ID to {PROJECT_ID} ({DISPLAY})')
    repo = os.environ['GITHUB_REPOSITORY']
    folder = ROOT / 'dist' / 'curseforge'
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder / f'{NAME}-{label}.zip'
    name = build_archive(args.tag, archive)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    try:
        release = json.loads(gh('release', 'view', args.tag, '--repo', repo, '--json', 'assets,body,isDraft,url'))
    except subprocess.CalledProcessError:
        if not args.dry_run:
            raise ValueError(f'GitHub release {args.tag} not found; create it before uploading') from None
        release = {'assets': [], 'body': '', 'isDraft': False, 'url': ''}  # a dry run may precede the release
    if release['isDraft']:
        raise ValueError('Publish the GitHub release before uploading to CurseForge')
    receipt_name = f'curseforge-{args.tag}.json'
    if any(a['name'] == receipt_name for a in release['assets']):
        gh('release', 'download', args.tag, '--repo', repo, '--pattern', receipt_name, '--dir', str(folder), '--clobber')
        receipt = json.loads((folder / receipt_name).read_text())
        if receipt['sha256'] != digest or str(receipt['projectId']) != project:
            raise ValueError('Existing upload receipt does not match the ZIP/project; review manually')
        print(f'Already uploaded: CurseForge file {receipt["fileId"]}; skipped.')
        return
    version_id = select_version(api_request('/game/versions', token), name)
    print(f'Validated {archive.name} ({len(addon_folders())} addon folders); CurseForge game version {name} = {version_id}.')
    if args.dry_run:
        print('Dry run complete; no upload performed.')
        summary(f'## CurseForge dry run\n\n{archive.name}, WoW {name} (id {version_id}). Nothing uploaded.')
        return
    metadata = upload_metadata(release['body'] or release['url'], label, version_id, args.release_type)
    data, content_type = multipart(metadata, archive)
    # Deliberately no retry: the upload POST is not idempotent.
    result = api_request(f'/projects/{project}/upload-file', token, data, content_type)
    file_id = result.get('id')
    if not isinstance(file_id, int) or file_id <= 0:
        raise RuntimeError('Upload response lacked a file ID; check CurseForge Files before retrying.')
    receipt_path = folder / receipt_name
    receipt_path.write_text(json.dumps({'projectId': int(project), 'fileId': file_id, 'tag': args.tag,
                                        'sha256': digest, 'gameVersionId': version_id}, indent=2) + '\n')
    print(f'Upload accepted: CurseForge project {project}, file {file_id}. Moderation may still be pending.')
    try:
        gh('release', 'upload', args.tag, str(receipt_path), '--repo', repo)
    except subprocess.CalledProcessError:
        raise RuntimeError(f'Upload succeeded (file {file_id}) but saving the GitHub receipt failed. Do not rerun before checking CurseForge.') from None
    summary(f'## CurseForge upload\n\nProject {project}, file {file_id}: {DISPLAY} {label} ({args.release_type}), WoW {name}.\n\n'
            'CurseForge may still be reviewing it.')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, KeyError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        print(f'Error: {error}', file=sys.stderr)
        sys.exit(1)
