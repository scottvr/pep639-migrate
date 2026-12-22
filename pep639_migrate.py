#!/usr/bin/env python3
"""pep639_migrate.py: move pyproject.toml license metadata to PEP 639, in bulk.

    pep639_migrate.py ROOT [ROOT ...] [--map CLASSIFIER=SPDX ...] [--unlicensed SPDX] [--apply]

Finds every pyproject.toml under the ROOTs (skipping hidden directories, venvs, node_modules, build dirs) and,
following setuptools' "Migrating to PEP 639 License Expressions" guide:

  - takes the license from what the project already says, in this order: an existing
    `license = "..."` string, the text of `license = {text = ...}`, the `License ::` classifiers,
    and (to settle an ambiguous classifier, or when nothing else says) the LICENSE file's wording;
  - writes `license = "<SPDX expression>"`, drops the `License ::` classifiers, turns
    `license = {file = X}` into `license-files = [X]`, and raises the build backend's minimum
    version to one that supports PEP 639.

It keeps whatever license the project declared: it changes the syntax, not the choice.

Decisions you make once, for all projects, as arguments:
  --map 'License :: OSI Approved :: BSD License=BSD-3-Clause'
        settles a classifier that names no single license (BSD without a clause count, GPL
        without "only"/"or later", Apache without a version). Also accepts a free-text
        `license = {text=...}` value on the left. Repeat as needed.
  --map GPL-3.0=GPL-3.0-or-later
        the same for a LICENSE file whose wording names a GPL family but not "only"/"or later"
        (keys: GPL-2.0, GPL-3.0, LGPL-3.0, AGPL-3.0).
  --owner scottvr [--local]
        only projects whose git origin contains this name (third-party clones, vendored SDKs and
        other people's code are left out); --local adds repositories with no origin remote.
  --unlicensed SPDX
        what to declare for projects that declare nothing. Without it they are listed, not changed.

Default is a dry run: a report of every project (what it says now, what it would get, or why it
needs a decision). --apply writes the changes, only where the result is fully determined, only in
git repositories with a clean working tree (so every change is a reviewable diff), and commits
nothing. Projects using setup.py/setup.cfg only, or Poetry's old [tool.poetry] table, are reported,
never changed.

Needs Python 3.11+, tomlkit and packaging>=24.2.
"""
import argparse
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import tomlkit
from packaging.licenses import InvalidLicenseExpression, canonicalize_license_expression

SKIP_DIRS = {'.git', 'node_modules', '.venv', 'venv', 'env', '.tox', '.nox', 'build', 'dist',
             'site-packages', '__pycache__', '.mypy_cache', '.pytest_cache', '.eggs'}

# Classifier -> SPDX, from PEP 639's appendix, for the classifiers that name exactly one license.
CERTAIN = {
    'License :: OSI Approved :: MIT License': 'MIT',
    'License :: OSI Approved :: MIT No Attribution License (MIT-0)': 'MIT-0',
    'License :: OSI Approved :: ISC License (ISCL)': 'ISC',
    'License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)': 'MPL-2.0',
    'License :: OSI Approved :: The Unlicense (Unlicense)': 'Unlicense',
    'License :: OSI Approved :: GNU General Public License v2 or later (GPLv2+)': 'GPL-2.0-or-later',
    'License :: OSI Approved :: GNU General Public License v3 or later (GPLv3+)': 'GPL-3.0-or-later',
    'License :: OSI Approved :: GNU Lesser General Public License v2 or later (LGPLv2+)': 'LGPL-2.0-or-later',
    'License :: OSI Approved :: GNU Lesser General Public License v3 or later (LGPLv3+)': 'LGPL-3.0-or-later',
    'License :: OSI Approved :: GNU Affero General Public License v3 or later (AGPLv3+)': 'AGPL-3.0-or-later',
    'License :: OSI Approved :: Boost Software License 1.0 (BSL-1.0)': 'BSL-1.0',
    'License :: OSI Approved :: zlib/libpng License': 'Zlib',
    'License :: CC0 1.0 Universal (CC0 1.0) Public Domain Dedication': 'CC0-1.0',
}
# Classifiers naming a family, not a license: the LICENSE file's wording may settle these
# (FAMILY gives the IDs it may settle to); otherwise --map must.
FAMILY = {
    'License :: OSI Approved :: BSD License': {'BSD-2-Clause', 'BSD-3-Clause', '0BSD'},
    'License :: OSI Approved :: Apache Software License': {'Apache-2.0', 'Apache-1.1'},
    'License :: OSI Approved :: GNU General Public License v3 (GPLv3)': set(),   # only vs or-later
    'License :: OSI Approved :: GNU General Public License v2 (GPLv2)': set(),
    'License :: OSI Approved :: GNU General Public License (GPL)': set(),
    'License :: OSI Approved :: GNU Lesser General Public License v3 (LGPLv3)': set(),
    'License :: OSI Approved :: GNU Affero General Public License v3': set(),
}
# LICENSE file wording -> SPDX (first match wins; order matters: BSD-3 before BSD-2).
FILE_SIGNS = [
    (r'PolyForm Noncommercial License 1\.0\.0', 'PolyForm-Noncommercial-1.0.0'),
    (r'Apache License\s+Version 2\.0', 'Apache-2.0'),
    (r'GNU AFFERO GENERAL PUBLIC LICENSE\s+Version 3', 'AGPL-3.0'),
    (r'GNU LESSER GENERAL PUBLIC LICENSE\s+Version 3', 'LGPL-3.0'),
    (r'GNU GENERAL PUBLIC LICENSE\s+Version 3', 'GPL-3.0'),
    (r'GNU GENERAL PUBLIC LICENSE\s+Version 2', 'GPL-2.0'),
    (r'Mozilla Public License,?\s+(Version|v\.)\s*2\.0', 'MPL-2.0'),
    (r'This is free and unencumbered software released into the public domain', 'Unlicense'),
    (r'Permission is hereby granted, free of charge', 'MIT'),
    (r'Neither the name of', 'BSD-3-Clause'),
    (r'Redistribution and use in source and binary forms', 'BSD-2-Clause'),
    (r'Permission to use, copy, modify, and/or distribute this software for any purpose', 'ISC'),
]
LICENSE_GLOBS = ('LICEN[CS]E*', 'COPYING*')
# Minimum backend versions with PEP 639 (`license` as an SPDX string and `license-files`).
BACKENDS = {'setuptools': '77.0', 'hatchling': '1.27', 'flit_core': '3.12', 'pdm-backend': '2.4'}


def find(roots):
    for root in roots:
        stack = [Path(root)]
        while stack:
            d = stack.pop()
            try:
                entries = list(d.iterdir())
            except (PermissionError, OSError):
                continue
            for e in entries:
                if (e.is_dir() and not e.is_symlink() and e.name not in SKIP_DIRS and not e.name.startswith('.')
                        and not e.name.endswith('.egg-info')):
                    stack.append(e)
                elif e.name == 'pyproject.toml':
                    yield e


def spdx(expr):
    try:
        return canonicalize_license_expression(expr)
    except InvalidLicenseExpression:
        return None


def license_file_id(proj, name=None):
    files = [proj / name] if name else [f for g in LICENSE_GLOBS for f in sorted(proj.glob(g)) if f.is_file()]
    for f in files:
        try:
            text = f.read_text(errors='ignore')[:20000]
        except OSError:
            continue
        for pat, sid in FILE_SIGNS:
            if re.search(pat, text, re.I):
                return sid, f.name
    return None, (files[0].name if files else None)


def origin(proj):
    r = subprocess.run(['git', '-C', str(proj), 'remote', 'get-url', 'origin'], capture_output=True, text=True)
    if r.returncode == 0:
        return r.stdout.strip()
    r = subprocess.run(['git', '-C', str(proj), 'rev-parse', '--show-toplevel'], capture_output=True, text=True)
    return 'local git, no origin' if r.returncode == 0 else 'not in git'


def git_state(proj):
    r = subprocess.run(['git', '-C', str(proj), 'status', '--porcelain', '--', '.'], capture_output=True, text=True)
    if r.returncode != 0:
        return 'not a git repository'
    return 'uncommitted changes' if r.stdout.strip() else 'clean'


def plan(path, maps, unlicensed):
    """Returns (current, proposal, reason-or-None, details) for one pyproject.toml."""
    proj = path.parent
    try:
        data = tomllib.loads(path.read_text())
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        return '-', None, f'unreadable TOML: {e}', {}
    project = data.get('project')
    if project is None:
        why = 'Poetry [tool.poetry] metadata, not [project]' if 'poetry' in data.get('tool', {}) else 'no [project] table (setup.py/setup.cfg?)'
        return '-', None, why, {}
    if 'license' in project.get('dynamic', []):
        return 'dynamic', None, 'license is dynamic (set by setup.py)', {}
    lic = project.get('license')
    classifiers = [c for c in project.get('classifiers', []) if c.startswith('License ::')]
    backend = data.get('build-system', {}).get('build-backend', '')
    bname = next((n for prefix, n in (('setuptools', 'setuptools'), ('hatchling', 'hatchling'),
                                      ('flit_core', 'flit_core'), ('pdm.backend', 'pdm-backend'))
                  if backend.startswith(prefix)), None)
    current = (f'license={lic!r}' if lic is not None else 'no license field') + (f'; {len(classifiers)} License:: classifier(s)' if classifiers else '')
    det = {'classifiers': classifiers, 'backend': bname or backend or '(none)', 'license_file': None}
    if isinstance(lic, str):
        sid = spdx(maps.get(lic, lic))
        if sid and not classifiers:
            return current, None, 'already PEP 639', det
        if not sid:
            return current, None, f'license string {lic!r} is not an SPDX expression (give --map {lic!r}=SPDX)', det
        return current, sid, None, det
    candidates = []
    if isinstance(lic, dict) and 'text' in lic:
        t = lic['text'].strip()
        sid = spdx(maps.get(t, t))
        if not sid:
            return current, None, f'license text {t[:40]!r} is not an SPDX expression (give --map {t[:40]!r}=SPDX)', det
        candidates.append(sid)
    fname = lic.get('file') if isinstance(lic, dict) else None
    if fname:
        det['license_file'] = fname
    file_sid, found = license_file_id(proj, fname)
    for c in classifiers:
        if c in maps:
            candidates.append(maps[c])
        elif c in CERTAIN:
            candidates.append(CERTAIN[c])
        elif c in FAMILY and file_sid in FAMILY[c]:
            candidates.append(file_sid)
        else:
            hint = f' (LICENSE file reads as {file_sid})' if file_sid else ''
            return current, None, f'classifier {c.split(" :: ")[-1]!r} names no single license{hint}: give --map', det
    if not candidates and file_sid:
        if file_sid in maps:
            candidates.append(maps[file_sid])
        elif file_sid in ('GPL-3.0', 'GPL-2.0', 'LGPL-3.0', 'AGPL-3.0'):
            return current, None, (f'LICENSE file reads as {file_sid}; "-only" or "-or-later" is a decision: '
                                   f'give --map {file_sid}={file_sid}-or-later (or -only)'), det
        else:
            candidates.append(file_sid)
    if not candidates:
        if unlicensed:
            candidates.append(unlicensed)
        else:
            return current, None, 'declares no license' + (f' (has {found})' if found else ' and has no LICENSE file'), det
    ids = {spdx(c) for c in candidates}
    if None in ids:
        return current, None, f'not an SPDX expression: {candidates}', det
    if len(ids) > 1:
        return current, None, f'sources disagree: {sorted(ids)}', det
    return current, ids.pop(), None, det


def bump_requires(doc, bname):
    if bname not in BACKENDS:
        return False
    req = doc.get('build-system', {}).get('requires')
    if req is None:
        return False
    want = BACKENDS[bname]
    for i, r in enumerate(list(req)):
        m = re.match(rf'^\s*({re.escape(bname)}|{re.escape(bname.replace("-", "_"))})\s*(.*)$', str(r))
        if m:
            spec = m.group(2)
            lo = re.search(r'>=\s*([\d.]+)', spec)
            if lo and tuple(int(x) for x in lo.group(1).split('.')) >= tuple(int(x) for x in want.split('.')):
                return False
            rest = re.sub(r'>=\s*[\d.]+\s*,?\s*', '', spec).strip().lstrip(',').strip()
            req[i] = f'{m.group(1)}>={want}' + (f',{rest}' if rest else '')
            return True
    return False


def apply(path, sid, det):
    raw = path.read_bytes().decode('utf-8')   # bytes, so CRLF files keep their line endings
    nl = '\r\n' if '\r\n' in raw else '\n'
    doc = tomlkit.parse(raw.replace('\r\n', '\n'))
    project = doc['project']
    project['license'] = sid
    if det.get('license_file'):
        project['license-files'] = [det['license_file']]
    if 'classifiers' in project:
        keep = [c for c in project['classifiers'] if not str(c).startswith('License ::')]
        arr = tomlkit.array()
        arr.multiline(True)
        arr.extend(keep)
        if keep:
            project['classifiers'] = arr
        else:
            del project['classifiers']
    bumped = bump_requires(doc, det['backend'])
    out = tomlkit.dumps(doc)
    path.write_bytes((out.replace('\n', nl) if nl != '\n' else out).encode('utf-8'))
    return bumped


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('roots', nargs='+')
    ap.add_argument('--map', action='append', default=[], metavar='CLASSIFIER=SPDX')
    ap.add_argument('--unlicensed', metavar='SPDX')
    ap.add_argument('--owner', action='append', default=[], metavar='NAME',
                    help='only projects whose git origin URL contains NAME (repeatable), plus --local ones')
    ap.add_argument('--local', action='store_true', help='with --owner: also projects with no origin remote')
    ap.add_argument('--apply', action='store_true')
    a = ap.parse_args()
    maps = {}
    for m in a.map:
        k, _, v = m.rpartition('=')
        if not spdx(v):
            sys.exit(f'--map {m!r}: {v!r} is not an SPDX expression')
        maps[k.strip()] = v.strip()
    if a.unlicensed and not spdx(a.unlicensed):
        sys.exit(f'--unlicensed {a.unlicensed!r} is not an SPDX expression')
    counts = {}
    print('project\tnow\tbackend\tresult')
    for path in sorted(find(a.roots)):
        if a.owner:
            o = origin(path.parent)
            local = o in ('local git, no origin', 'not in git')
            if not (any(n.lower() in o.lower() for n in a.owner) or (a.local and local)):
                continue
        cur, sid, why, det = plan(path, maps, a.unlicensed)
        if sid is None:
            status = why
        elif not a.apply:
            status = f'WOULD SET {sid}'
        else:
            g = git_state(path.parent)
            if g != 'clean':
                status = f'skipped ({g}); would set {sid}'
            else:
                bumped = apply(path, sid, det)
                status = f'SET {sid}' + (f'; {det["backend"]} minimum raised' if bumped else '')
            if det['backend'] == '(none)':
                status += '; no [build-system]: add one requiring setuptools>=77'
        key = status.split(' ')[0] if sid else ('ok' if why == 'already PEP 639' else 'needs a decision or manual')
        counts[key] = counts.get(key, 0) + 1
        print(f'{path.parent}\t{cur}\t{det.get("backend", "-")}\t{status}')
    print('# ' + ', '.join(f'{k}: {v}' for k, v in sorted(counts.items())), file=sys.stderr)


if __name__ == '__main__':
    main()
