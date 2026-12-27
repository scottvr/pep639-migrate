#!/usr/bin/env python3
"""pep639_migrate.py: move pyproject.toml license metadata to PEP 639, in bulk.

    pep639_migrate.py ROOT [ROOT ...] [--map DECLARED=SPDX ...] [--unlicensed SPDX] [--apply]

Finds every pyproject.toml under the ROOTs (skipping hidden directories, venvs, node_modules, build
dirs) and moves its license metadata to the new form, following PEP 639 ("Converting legacy
metadata" and its classifier appendix) and setuptools' "Migrating to PEP 639 License Expressions":

  - takes the license the project already declares: a `license = "..."` string, the text of
    `license = {text = ...}`, or its `License ::` classifier. Only when none of those exist does
    it read the LICENSE file(s);
  - writes `license = "<SPDX expression>"`, drops the `License ::` classifiers, turns
    `license = {file = X}` into `license-files`, and raises the build backend's minimum version to
    one that supports PEP 639.

It keeps whatever license the project declared: it changes the syntax, not the choice. Where the
declaration does not name one license, it stops and prints the --map that would settle it.

Decisions you make once, for all projects, as arguments:
  --map 'License :: OSI Approved :: BSD License=BSD-3-Clause'
        settles a classifier that names no single license. PEP 639 forbids guessing these, so the
        LICENSE file is only used to suggest the answer, and to stop where it contradicts yours.
  --map 'Apache 2=Apache-2.0'
        the same for a `license = {text = ...}` or `license = "..."` that is not an SPDX expression.
  --map GPL-3.0=GPL-3.0-or-later
        the same for a LICENSE file (or a deprecated SPDX ID) that does not say "only" or "or later".
  --map 'Apache-2.0 + MIT=Apache-2.0 OR MIT'
        the same for several licenses found together. The report prints the exact left-hand side.
  --unlicensed SPDX
        what to declare for projects that declare nothing and have no license file.
  --owner scottvr [--local]
        only projects whose git origin contains this name (third-party clones, vendored SDKs and
        other people's code are left out); --local adds repositories with no origin remote.

Default is a dry run: a report of every project (what it says now, what it would get, or why it
needs a decision). --apply prints the same report, asks you to confirm it (--yes confirms in
advance), and writes only fully determined changes, only to files tracked in git with a clean
working tree (so every change is a reviewable diff). It commits nothing. Each result is re-parsed
before writing, and refused if anything but the license metadata and the backend minimum differs.

Projects using setup.py/setup.cfg only, or Poetry's old [tool.poetry] table, are reported, never
changed. Needs Python 3.11+, tomlkit and packaging>=24.2.
"""
import argparse
import copy
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import tomlkit
import tomlkit.items
from packaging.licenses import InvalidLicenseExpression, canonicalize_license_expression
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

SKIP_DIRS = {'.git', 'node_modules', '.venv', 'venv', 'env', '.tox', '.nox', 'build', 'dist',
             'site-packages', '__pycache__', '.mypy_cache', '.pytest_cache', '.eggs'}
OSI = 'License :: OSI Approved :: '

# Classifier -> SPDX. Only where the classifier carries the ID or version, or SPDX has one entry for
# that name, and never for a classifier that PEP 639's appendix lists as ambiguous.
CERTAIN = {
    'License :: Aladdin Free Public License (AFPL)': 'Aladdin',
    'License :: CC0 1.0 Universal (CC0 1.0) Public Domain Dedication': 'CC0-1.0',
    'License :: CeCILL-B Free Software License Agreement (CECILL-B)': 'CECILL-B',
    'License :: CeCILL-C Free Software License Agreement (CECILL-C)': 'CECILL-C',
    'License :: Nokia Open Source License (NOKOS)': 'Nokia',
    OSI + 'Attribution Assurance License': 'AAL',
    OSI + 'Blue Oak Model License (BlueOak-1.0.0)': 'BlueOak-1.0.0',
    OSI + 'Boost Software License 1.0 (BSL-1.0)': 'BSL-1.0',
    OSI + 'CEA CNRS Inria Logiciel Libre License, version 2.1 (CeCILL-2.1)': 'CECILL-2.1',
    OSI + 'CMU License (MIT-CMU)': 'MIT-CMU',
    OSI + 'Common Development and Distribution License 1.0 (CDDL-1.0)': 'CDDL-1.0',
    OSI + 'Common Public License': 'CPL-1.0',
    OSI + 'Eclipse Public License 1.0 (EPL-1.0)': 'EPL-1.0',
    OSI + 'Eclipse Public License 2.0 (EPL-2.0)': 'EPL-2.0',
    OSI + 'Educational Community License, Version 2.0 (ECL-2.0)': 'ECL-2.0',
    OSI + 'European Union Public Licence 1.0 (EUPL 1.0)': 'EUPL-1.0',
    OSI + 'European Union Public Licence 1.1 (EUPL 1.1)': 'EUPL-1.1',
    OSI + 'European Union Public Licence 1.2 (EUPL 1.2)': 'EUPL-1.2',
    OSI + 'GNU Affero General Public License v3 or later (AGPLv3+)': 'AGPL-3.0-or-later',
    OSI + 'GNU General Public License v2 or later (GPLv2+)': 'GPL-2.0-or-later',
    OSI + 'GNU General Public License v3 or later (GPLv3+)': 'GPL-3.0-or-later',
    OSI + 'GNU Lesser General Public License v3 or later (LGPLv3+)': 'LGPL-3.0-or-later',
    OSI + 'Historical Permission Notice and Disclaimer (HPND)': 'HPND',
    OSI + 'IBM Public License': 'IPL-1.0',
    OSI + 'ISC License (ISCL)': 'ISC',
    OSI + 'MIT License': 'MIT',
    OSI + 'MIT No Attribution License (MIT-0)': 'MIT-0',
    OSI + 'MirOS License (MirOS)': 'MirOS',
    OSI + 'Motosoto License': 'Motosoto',
    OSI + 'Mozilla Public License 1.0 (MPL)': 'MPL-1.0',
    OSI + 'Mozilla Public License 1.1 (MPL 1.1)': 'MPL-1.1',
    OSI + 'Mozilla Public License 2.0 (MPL 2.0)': 'MPL-2.0',
    OSI + 'Mulan Permissive Software License v2 (MulanPSL-2.0)': 'MulanPSL-2.0',
    OSI + 'NASA Open Source Agreement v1.3 (NASA-1.3)': 'NASA-1.3',
    OSI + 'Nethack General Public License': 'NGPL',
    OSI + 'Nokia Open Source License': 'Nokia',
    OSI + 'Open Group Test Suite License': 'OGTSL',
    OSI + 'Open Software License 3.0 (OSL-3.0)': 'OSL-3.0',
    OSI + 'PostgreSQL License': 'PostgreSQL',
    OSI + 'Ricoh Source Code Public License': 'RSCPL',
    OSI + 'SIL Open Font License 1.1 (OFL-1.1)': 'OFL-1.1',
    OSI + 'Sleepycat License': 'Sleepycat',
    OSI + 'Sun Public License': 'SPL-1.0',
    OSI + 'The Unlicense (Unlicense)': 'Unlicense',
    OSI + 'Universal Permissive License (UPL)': 'UPL-1.0',
    OSI + 'University of Illinois/NCSA Open Source License': 'NCSA',
    OSI + 'Vovida Software License 1.0': 'VSL-1.0',
    OSI + 'Zero-Clause BSD (0BSD)': '0BSD',
    OSI + 'zlib/libpng License': 'Zlib',
}


def _gnu(*ids):
    return tuple(f'{i}-{s}' for i in ids for s in ('only', 'or-later'))


# Classifiers that name no single license -> the IDs they may stand for. Never settled without --map.
AMBIGUOUS = {
    # PEP 639's own list
    OSI + 'Academic Free License (AFL)': ('AFL-1.1', 'AFL-1.2', 'AFL-2.0', 'AFL-2.1', 'AFL-3.0'),
    OSI + 'Apache Software License': ('Apache-2.0', 'Apache-1.1', 'Apache-1.0'),
    OSI + 'Apple Public Source License': ('APSL-1.0', 'APSL-1.1', 'APSL-1.2', 'APSL-2.0'),
    OSI + 'Artistic License': ('Artistic-1.0', 'Artistic-1.0-cl8', 'Artistic-1.0-Perl', 'Artistic-2.0'),
    OSI + 'BSD License': ('BSD-3-Clause', 'BSD-2-Clause', 'BSD-2-Clause-Patent', 'BSD-4-Clause', '0BSD'),
    OSI + 'GNU Affero General Public License v3': _gnu('AGPL-3.0'),
    OSI + 'GNU Free Documentation License (FDL)': _gnu('GFDL-1.1', 'GFDL-1.2', 'GFDL-1.3'),
    OSI + 'GNU General Public License (GPL)': _gnu('GPL-1.0', 'GPL-2.0', 'GPL-3.0'),
    OSI + 'GNU General Public License v2 (GPLv2)': _gnu('GPL-2.0'),
    OSI + 'GNU General Public License v3 (GPLv3)': _gnu('GPL-3.0'),
    OSI + 'GNU Lesser General Public License v2 (LGPLv2)': _gnu('LGPL-2.0', 'LGPL-2.1'),
    OSI + 'GNU Lesser General Public License v2 or later (LGPLv2+)': ('LGPL-2.0-or-later', 'LGPL-2.1-or-later'),
    OSI + 'GNU Lesser General Public License v3 (LGPLv3)': _gnu('LGPL-3.0'),
    OSI + 'GNU Library or Lesser General Public License (LGPL)': _gnu('LGPL-2.0', 'LGPL-2.1', 'LGPL-3.0'),
    # Not on the PEP's list, but SPDX has more than one entry they could mean
    'License :: Eiffel Forum License (EFL)': ('EFL-1.0', 'EFL-2.0'),
    'License :: Netscape Public License (NPL)': ('NPL-1.0', 'NPL-1.1'),
    OSI + 'Eiffel Forum License': ('EFL-1.0', 'EFL-2.0'),
    OSI + 'Python License (CNRI Python License)': ('CNRI-Python', 'CNRI-Python-GPL-Compatible'),
    OSI + 'Python Software Foundation License': ('PSF-2.0', 'Python-2.0', 'Python-2.0.1'),
    OSI + 'Qt Public License (QPL)': ('QPL-1.0', 'QPL-1.0-INRIA-2004'),
    OSI + 'W3C License': ('W3C', 'W3C-19980720', 'W3C-20150513'),
    OSI + 'Zope Public License': ('ZPL-1.1', 'ZPL-2.0', 'ZPL-2.1'),
    # The PEP lets tools map these to LicenseRef-Public-Domain / LicenseRef-Proprietary with a
    # warning, or treat them as ambiguous. This one treats them as ambiguous.
    'License :: Public Domain': ('LicenseRef-Public-Domain', 'CC0-1.0', 'Unlicense'),
    'License :: Free For Educational Use': ('LicenseRef-Proprietary',),
    'License :: Free For Home Use': ('LicenseRef-Proprietary',),
    'License :: Free for non-commercial use': ('LicenseRef-Proprietary',),
    'License :: Freely Distributable': ('LicenseRef-Proprietary',),
    'License :: Free To Use But Restricted': ('LicenseRef-Proprietary',),
    'License :: Freeware': ('LicenseRef-Proprietary',),
    'License :: Other/Proprietary License': ('LicenseRef-Proprietary',),
    # No SPDX ID at all
    'License :: DFSG approved': (),
    'License :: GUST Font License 1.0': (),
    'License :: GUST Font License 2006-09-30': (),
    'License :: OSI Approved': (),
    'License :: Repoze Public License': (),
}
# IDs the SPDX list marks deprecated (mostly GNU ones that do not say "only" or "or later").
DEPRECATED = set("""
    AGPL-1.0 AGPL-3.0 BSD-2-Clause-FreeBSD BSD-2-Clause-NetBSD GFDL-1.1 GFDL-1.2 GFDL-1.3 GPL-1.0
    GPL-1.0+ GPL-2.0 GPL-2.0+ GPL-2.0-with-GCC-exception GPL-2.0-with-autoconf-exception
    GPL-2.0-with-bison-exception GPL-2.0-with-classpath-exception GPL-2.0-with-font-exception
    GPL-3.0 GPL-3.0+ GPL-3.0-with-GCC-exception GPL-3.0-with-autoconf-exception LGPL-2.0 LGPL-2.0+
    LGPL-2.1 LGPL-2.1+ LGPL-3.0 LGPL-3.0+ Net-SNMP Nunit StandardML-NJ bzip2-1.0.5 eCos-2.0
    wxWindows
""".split())
# LICENSE file wording -> SPDX: every pattern must be found, and the last one (if any) must not be.
# Matched against the text with all whitespace runs collapsed to one space.
BSD = r'Redistribution and use in source and binary forms'
ENDORSE = r'Neither the names? of|not be used to endorse'
NOT_BSD = r'advertising materials|Apache Software Foundation|end-user documentation'
ISC_GRANT = r'Permission to use, copy, modify, and(/or)? distribute this software for any purpose'
FILE_SIGNS = [
    ('PolyForm-Noncommercial-1.0.0', [r'PolyForm Noncommercial License 1\.0\.0'], None),
    ('Apache-2.0', [r'Apache License,? Version 2\.0'], None),
    ('AGPL-3.0', [r'GNU AFFERO GENERAL PUBLIC LICENSE Version 3'], None),
    ('LGPL-3.0', [r'GNU LESSER GENERAL PUBLIC LICENSE Version 3'], None),
    ('LGPL-2.1', [r'GNU LESSER GENERAL PUBLIC LICENSE Version 2\.1'], None),
    ('LGPL-2.0', [r'GNU LIBRARY GENERAL PUBLIC LICENSE Version 2'], None),
    ('GPL-3.0', [r'GNU GENERAL PUBLIC LICENSE Version 3'], None),
    ('GPL-2.0', [r'GNU GENERAL PUBLIC LICENSE Version 2'], None),
    ('MPL-2.0', [r'Mozilla Public License,? (Version|v\.) ?2\.0'], None),
    ('Unlicense', [r'This is free and unencumbered software released into the public domain'], None),
    ('BSL-1.0', [r'Boost Software License - Version 1\.0'], None),
    ('MIT', [r'Permission is hereby granted, free of charge, to any person obtaining a copy',
             r'above copyright notice and this permission notice'], None),
    ('BSD-3-Clause', [BSD, ENDORSE], NOT_BSD),
    ('BSD-2-Clause', [BSD], f'{NOT_BSD}|{ENDORSE}'),
    ('ISC', [ISC_GRANT, r'provided that the above copyright notice'], None),
    ('0BSD', [ISC_GRANT], r'provided that the above copyright notice'),
]
LICENSE_GLOBS = ('LICEN[CS]E*', 'COPYING*')
# What setuptools and hatchling ship by default while `license-files` is not set.
SHIPPED_GLOBS = LICENSE_GLOBS + ('NOTICE*', 'AUTHORS*')
UNREADABLE = 'unrecognized'
# Backend module -> (distribution, first version with PEP 639 support).
BACKENDS = {'setuptools': ('setuptools', '77.0'), 'hatchling': ('hatchling', '1.27'),
            'flit_core': ('flit-core', '3.12'), 'pdm.backend': ('pdm-backend', '2.4')}


class Stop(Exception):
    """This project needs a decision or a hand edit; the message says which."""


@dataclass
class Plan:
    now: str = '-'
    backend: str = '-'
    sid: str | None = None      # the license expression to declare
    why: str = ''               # if there is nothing to write: why
    out: bytes | None = None    # the new file contents
    raw: bytes = b''
    raised: bool = False
    only_minimum: bool = False
    done: bool = False          # already in the new form
    notes: list = field(default_factory=list)


def find(roots):
    for root in roots:
        stack = [Path(root)]
        while stack:
            d = stack.pop()
            try:
                entries = list(d.iterdir())
            except OSError:
                continue
            for e in entries:
                if e.is_symlink():
                    continue
                if e.name == 'pyproject.toml':
                    yield e
                elif (e.name not in SKIP_DIRS and not e.name.startswith('.')
                      and not e.name.endswith('.egg-info') and e.is_dir()):
                    stack.append(e)


def spdx(expr):
    try:
        return str(canonicalize_license_expression(expr))
    except InvalidLicenseExpression:
        return None


def ids_in(expr):
    """The license IDs in a canonical SPDX expression, without operators and exceptions."""
    words = re.sub(r'\bWITH\s+\S+', '', re.sub(r'[()]', ' ', expr)).split()
    return {w for w in words if w not in ('AND', 'OR')}


def deprecated_in(expr):
    return sorted(i for i in ids_in(expr) if i in DEPRECATED)


def agrees(expr, options):
    """Does the expression contain one of these IDs? A bare GNU ID agrees with its -only/-or-later."""
    return any(i == o or i in (f'{o}-only', f'{o}-or-later', f'{o}+') for i in ids_in(expr) for o in options)


def suggest(key, value='SPDX'):
    return f"--map '{key}={value}'"


def read_license_text(text):
    text = re.sub(r'\s+', ' ', text)
    return [sid for sid, need, never in FILE_SIGNS
            if all(re.search(n, text, re.I) for n in need) and not (never and re.search(never, text, re.I))]


def license_files(proj, name=None):
    """(names, sorted IDs they read as); UNREADABLE stands for a file whose wording is not known."""
    paths = [proj / name] if name else sorted({f for g in LICENSE_GLOBS for f in proj.glob(g) if f.is_file()})
    found = set()
    for f in paths:
        found.update(read_license_text(f.read_text(encoding='utf-8', errors='ignore')) or [UNREADABLE])
    return [f.name for f in paths], sorted(found)


def check_license_path(proj, name):
    """PEP 639: license-files entries are relative, use '/', have no '..', and must match a UTF-8 file."""
    if not re.fullmatch(r'[\w.\-/]+', name, re.A) or name.startswith('/') or '..' in name.split('/'):
        raise Stop(f'license file path {name!r} is not allowed in license-files: rename or move it')
    if not (proj / name).is_file():
        raise Stop(f'license file {name!r} does not exist: license-files must match a file')
    try:
        (proj / name).read_bytes().decode('utf-8')
    except UnicodeDecodeError:
        raise Stop(f'license file {name!r} is not UTF-8, which PEP 639 requires') from None


# --- which license ---------------------------------------------------------------------------------

def declared(value, maps, what):
    """A license string or {text = ...} value -> SPDX expression."""
    value = value.strip()
    if not value:
        raise Stop(f'{what} is empty: edit by hand')
    sid = spdx(maps.get(value, value))
    if sid and not deprecated_in(sid):
        return sid
    if '\n' in value or len(value) > 100:
        reads = read_license_text(value)
        raise Stop(f'{what} is a whole license text' + (f' (reads as {" + ".join(reads)})' if reads else '')
                   + ': move it to a LICENSE file by hand')
    if sid:
        raise Stop(f'{what} {value!r} uses deprecated SPDX ID {", ".join(deprecated_in(sid))}: '
                   f'give {suggest(value)}')
    raise Stop(f'{what} {value!r} is not an SPDX expression: give {suggest(value)}')


def from_classifiers(classifiers, maps, files):
    """The `License ::` classifiers -> SPDX expression, by PEP 639's rules."""
    if len(classifiers) > 1:
        key = ' + '.join(sorted(classifiers))
        if key not in maps:
            raise Stop(f'{len(classifiers)} license classifiers, and PEP 639 forbids guessing whether that means '
                       f'AND or OR: give {suggest(key)}')
    else:
        key = classifiers[0]
        if key not in maps:
            if key in CERTAIN:
                return CERTAIN[key]
            options = AMBIGUOUS.get(key, ())
            hits = [o for o in options if agrees(o, files)]
            if len(hits) == 1:
                hint = f' (the LICENSE file reads as {hits[0]}): give {suggest(key, hits[0])}'
            else:
                hint = (f' (could be {", ".join(hits or options)})' if options else '') + f': give {suggest(key)}'
            raise Stop(f'classifier {key.split(" :: ")[-1]!r} names no single license{hint}')
    sid = spdx(maps[key])
    known = [f for f in files if f != UNREADABLE]
    if known and not agrees(sid, known):
        raise Stop(f'your --map says {sid}, but this project\'s LICENSE file reads as {" + ".join(known)}: '
                   'run it on its own with another --map, or edit by hand')
    return sid


def from_files(names, files, maps, unlicensed):
    if not names:
        if unlicensed:
            return spdx(unlicensed)
        raise Stop('declares no license and has no LICENSE file')
    key = ' + '.join(files)
    if files == [UNREADABLE]:
        raise Stop(f'declares no license, and the wording of {", ".join(names)} is not recognized: edit by hand')
    if UNREADABLE in files:
        raise Stop(f'declares no license, and {", ".join(names)} read as {key}: edit by hand')
    if key in maps:
        return spdx(maps[key])
    if len(files) > 1:
        raise Stop(f'declares no license, and {", ".join(names)} read as {key}: give {suggest(key)}')
    if key in DEPRECATED:
        raise Stop(f'LICENSE file reads as {key}; "-only" or "-or-later" is a decision: '
                   f'give {suggest(key, key + "-or-later")} (or -only)')
    return key


def choose(proj, project, classifiers, maps, unlicensed, notes):
    lic = project.get('license')
    if lic is not None and not isinstance(lic, (str, dict)):
        raise Stop('license is neither a string nor a table')
    if isinstance(lic, dict) and set(lic) not in ({'text'}, {'file'}):
        raise Stop('the license table must have exactly one key, text or file: edit by hand')
    fname = lic.get('file') if isinstance(lic, dict) else None
    if fname is not None:
        check_license_path(proj, fname)
    names, files = license_files(proj, fname)
    # PEP 639: a parent classifier next to its child says nothing more, and may be ignored.
    parents = [c for c in classifiers if any(o.startswith(c + ' :: ') for o in classifiers)]
    if parents:
        notes.append(f'ignored parent classifier {", ".join(parents)}')
        classifiers = [c for c in classifiers if c not in parents]

    value = lic if isinstance(lic, str) else (lic or {}).get('text')
    if value is not None:
        if isinstance(lic, str) and not classifiers and value not in maps and spdx(value):
            sid = spdx(value)   # already valid: a deprecated ID is worth a warning, not a stop
            if deprecated_in(sid):
                notes.append(f'deprecated SPDX ID {", ".join(deprecated_in(sid))}; {suggest(value)} would replace it')
                sid = value         # and is left exactly as written
        else:
            sid = declared(value, maps, 'license string' if isinstance(lic, str) else 'license text')
        for c in classifiers:
            options = [maps[c]] if c in maps else [CERTAIN[c]] if c in CERTAIN else AMBIGUOUS.get(c, ())
            if options and not any(agrees(sid, ids_in(o)) for o in options):
                raise Stop(f'sources disagree: license says {sid}, classifier says {c.split(" :: ")[-1]!r}: edit by hand')
    elif classifiers:
        sid = from_classifiers(classifiers, maps, files)
    else:
        return from_files(names, files, maps, unlicensed)
    known = [f for f in files if f != UNREADABLE]
    if known and not agrees(sid, known):
        notes.append(f'declared {sid} kept, but the LICENSE file reads as {" + ".join(known)}')
    return sid


# --- the build backend's minimum version -----------------------------------------------------------

def raise_minimum(req, want):
    """One requirement string -> the same with `>=want`, or None if it already excludes older versions."""
    r = Requirement(req)
    if r.url:
        raise Stop(f'{req!r} is a direct reference: check by hand that it is {want} or later')
    low = Version(want)
    probes = {Version('0'), Version('0.0.1'), low, Version(f'{want}.1'), Version('99999')}
    for s in r.specifier:
        v = Version(s.version.removesuffix('.*'))
        probes |= {v, Version(v.base_version + '.1')}
    allowed = [p for p in probes if r.specifier.contains(p, prereleases=True)]
    if not any(p >= low for p in allowed):
        raise Stop(f'{req!r} rules out every version with PEP 639 support ({want} or later): '
                   'keep the old form, or lift the limit first')
    if not any(p < low for p in allowed):
        return None
    rest = []
    for s in sorted(r.specifier, key=str):
        old = Version(s.version.removesuffix('.*')) < low
        if s.operator == '~=' and old:
            rest.append('==' + '.'.join(s.version.split('.')[:-1]) + '.*')
        elif not (s.operator in ('>=', '>', '!=') and old):
            rest.append(str(s))
    name = re.match(r'\s*([\w.\-]+)', req).group(1)
    return (name + (f'[{",".join(sorted(r.extras))}]' if r.extras else '') + ','.join([f'>={want}'] + rest)
            + (f'; {r.marker}' if r.marker else ''))


def backend_of(data):
    """(display name, distribution, minimum) of the build backend; the last two are None if unknown."""
    if 'build-system' not in data:
        return '(none)', None, None
    module = data['build-system'].get('build-backend', 'setuptools.build_meta:__legacy__').split(':')[0]
    for prefix, (dist, want) in BACKENDS.items():
        if module == prefix or module.startswith(prefix + '.'):
            return dist, dist, want
    return module, None, None


def new_requires(data, notes):
    """{index: new requirement} for [build-system].requires."""
    name, dist, want = backend_of(data)
    if name == '(none)':
        notes.append('no [build-system]: add one requiring setuptools>=77')
        return {}
    if dist is None:
        notes.append(f'check that your {name} version supports PEP 639')
        return {}
    changes, seen = {}, False
    for i, req in enumerate(data['build-system'].get('requires', [])):
        try:
            if canonicalize_name(Requirement(req).name) != dist:
                continue
            seen = True
            new = raise_minimum(req, want)
        except InvalidRequirement as e:
            raise Stop(f'cannot read build requirement {req!r}: {e}') from None
        if new:
            changes[i] = new
    if not seen:
        notes.append(f'{dist} is not in [build-system].requires: add {dist}>={want}')
    return changes


# --- the new file ----------------------------------------------------------------------------------

def new_license_files(proj, data, notes):
    """The `license-files` value to write, or None to leave it as it is."""
    project = data['project']
    current = project.get('license-files')
    if current is not None and not (isinstance(current, list) and all(isinstance(p, str) for p in current)):
        raise Stop('license-files is not a list of patterns (an older draft of PEP 639): edit by hand')
    lic = project.get('license')
    fname = lic.get('file') if isinstance(lic, dict) else None
    tool = 'license-files' in data.get('tool', {}).get('setuptools', {})
    for p in current or []:
        try:
            matched = any(proj.glob(p))
        except (ValueError, NotImplementedError):
            matched = False
        if not matched:
            notes.append(f'license-files pattern {p!r} matches no file: the license is not shipped, and PEP 639 calls it an error')
    if not fname:
        if tool:
            notes.append('[tool.setuptools] license-files is superseded by [project] license-files')
        return None
    if 'license-files' in project.get('dynamic', []):
        raise Stop('license-files is dynamic: edit by hand')
    if tool:
        raise Stop('has both license = {file = ...} and [tool.setuptools] license-files: merge them by hand')
    if current is not None:
        covered = any(proj / fname in proj.glob(p) for p in current)
        return None if covered else [*current, fname]
    # Setting license-files turns the backend's defaults off, so keep shipping what they matched.
    others = sorted({f.name for g in SHIPPED_GLOBS for f in proj.glob(g) if f.is_file()} - {fname})
    for o in others:
        check_license_path(proj, o)
    return [fname, *others]


def rewrite(raw, sid, files, requires):
    """The new file contents. Refuses if anything but the intended values would change."""
    text = raw.decode('utf-8')
    crlf = text.count('\r\n')
    if crlf and crlf != text.count('\n'):
        raise Stop('mixed line endings: normalize them first')
    text = text.replace('\r\n', '\n')

    want = copy.deepcopy(tomllib.loads(text))
    want['project']['license'] = sid
    if files is not None:
        want['project']['license-files'] = files
    keep = [c for c in want['project'].get('classifiers', []) if not c.startswith('License ::')]
    drop = 'classifiers' in want['project'] and keep != want['project']['classifiers']
    if drop and keep:
        want['project']['classifiers'] = keep
    elif drop:
        del want['project']['classifiers']
    for i, r in requires.items():
        want['build-system']['requires'][i] = r

    try:
        doc = tomlkit.parse(text)
        project = doc['project']
        if isinstance(project.get('license'), tomlkit.items.Table):
            del project['license']      # a [project.license] section: the string has to go above it
        if str(project.get('license', '')) != sid:
            project['license'] = sid
        if files is not None:
            project['license-files'] = files
        if drop and keep:
            arr = project['classifiers']
            for i in reversed(range(len(arr))):
                if str(arr[i]).startswith('License ::'):
                    del arr[i]
        elif drop:
            del project['classifiers']
        for i, r in requires.items():
            doc['build-system']['requires'][i] = r
        out = tomlkit.dumps(doc)
        same = tomllib.loads(out) == want
    except (tomlkit.exceptions.TOMLKitError, tomllib.TOMLDecodeError, LookupError, ValueError, TypeError) as e:
        raise Stop(f'could not rewrite this layout safely ({type(e).__name__}): edit by hand') from None
    if not same:
        raise Stop('rewriting this layout would change something else: edit by hand')
    return (out.replace('\n', '\r\n') if crlf else out).encode('utf-8')


def plan(path, maps, unlicensed=None):
    p = Plan()
    try:
        _plan(path, maps, unlicensed, p)
    except Stop as e:
        p.sid, p.out, p.why = None, None, str(e)
    except Exception as e:  # one odd file must not cost the report on all the others
        p.sid, p.out, p.why = None, None, f'unexpected {type(e).__name__} ({e}): edit by hand'
    return p


def _plan(path, maps, unlicensed, p):
    try:
        p.raw = path.read_bytes()
        data = tomllib.loads(p.raw.decode('utf-8'))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise Stop(f'unreadable: {e}') from None
    project = data.get('project')
    if project is None:
        raise Stop('Poetry [tool.poetry] metadata, not [project]' if 'poetry' in data.get('tool', {})
                   else 'no [project] table (setup.py/setup.cfg?)')
    p.backend = backend_of(data)[0]
    if 'license' in project.get('dynamic', []):
        p.now = 'dynamic'
        raise Stop('license is dynamic (set by setup.py)')
    lic = project.get('license')
    classifiers = [c for c in project.get('classifiers', []) if c.startswith('License ::')]
    shown = repr(lic) if len(repr(lic)) <= 100 else repr(lic)[:97] + '...'
    p.now = (f'license={shown}' if lic is not None else 'no license field') + (
        f'; {len(classifiers)} License:: classifier(s)' if classifiers else '')
    if 'classifiers' in project.get('dynamic', []):
        p.notes.append('classifiers are dynamic: remove any License :: ones where they are set')

    sid = choose(path.parent, project, classifiers, maps, unlicensed, p.notes)
    files = new_license_files(path.parent, data, p.notes)
    requires = new_requires(data, p.notes)
    if lic == sid and not classifiers and files is None and not requires:
        p.done, p.why = True, 'already PEP 639'
        return
    p.out = rewrite(p.raw, sid, files, requires)
    p.sid, p.raised = sid, bool(requires)
    p.only_minimum = lic == sid and not classifiers and files is None


# --- git, and the command line ---------------------------------------------------------------------

def git(proj, *args):
    return subprocess.run(['git', '-C', str(proj), *args], capture_output=True, text=True)


def origin(proj):
    r = git(proj, 'remote', 'get-url', 'origin')
    if r.returncode == 0:
        return r.stdout.strip()
    return 'local git, no origin' if git(proj, 'rev-parse', '--show-toplevel').returncode == 0 else 'not in git'


def git_state(proj):
    r = git(proj, 'status', '--porcelain', '--', '.')
    if r.returncode != 0:
        return 'not a git repository'
    if r.stdout.strip():
        return 'uncommitted changes'
    return 'clean' if git(proj, 'ls-files', '--error-unmatch', 'pyproject.toml').returncode == 0 else 'not tracked by git'


def parse_maps(items):
    maps = {}
    for m in items:
        k, _, v = m.rpartition('=')
        k, v = k.strip(), v.strip()
        if not k:
            sys.exit(f'--map {m!r}: expected DECLARED=SPDX')
        check_expression(f'--map {m!r}', v)
        if maps.get(k, v) != v:
            sys.exit(f'--map {k!r} is given twice, with different values')
        maps[k] = v
    return maps


def check_expression(what, v):
    if not spdx(v):
        sys.exit(f'{what}: {v!r} is not an SPDX expression')
    if deprecated_in(spdx(v)):
        sys.exit(f'{what}: {", ".join(deprecated_in(spdx(v)))} is a deprecated SPDX ID (GNU licenses need -only or -or-later)')


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('roots', nargs='+')
    ap.add_argument('--map', action='append', default=[], metavar='DECLARED=SPDX',
                    help='settle a declaration that names no single license, for every project (repeatable)')
    ap.add_argument('--unlicensed', metavar='SPDX', help='declare this where nothing is declared and there is no license file')
    ap.add_argument('--owner', action='append', default=[], metavar='NAME',
                    help='only projects whose git origin URL contains NAME (repeatable), plus --local ones')
    ap.add_argument('--local', action='store_true', help='with --owner: also projects with no origin remote')
    ap.add_argument('--apply', action='store_true', help='write the changes, after you confirm the report')
    ap.add_argument('--yes', action='store_true', help='with --apply: confirm in advance')
    a = ap.parse_args()
    maps = parse_maps(a.map)
    if a.unlicensed:
        check_expression('--unlicensed', a.unlicensed)
    if a.apply and not a.yes and not sys.stdin.isatty():
        sys.exit('--apply asks for confirmation; without a terminal, read the dry run and then add --yes')

    counts, todo = {}, []
    print('project\tnow\tbackend\tresult')
    for path in sorted(set(find(a.roots))):
        if a.owner:
            o = origin(path.parent)
            local = o in ('local git, no origin', 'not in git')
            if not (any(n.lower() in o.lower() for n in a.owner) or (a.local and local)):
                continue
        p = plan(path, maps, a.unlicensed)
        if p.out is None:
            key, status = ('ok' if p.done else 'needs a decision or a hand edit'), p.why
        else:
            state = git_state(path.parent)
            what = 'backend minimum' if p.only_minimum else p.sid
            if state == 'clean':
                key, status = 'ready', f'WOULD SET {what}'
                todo.append((path, p))
            else:
                key, status = 'skipped', f'skipped ({state}); would set {what}'
            if p.raised and not p.only_minimum:
                status += f'; {p.backend} minimum raised'
        counts[key] = counts.get(key, 0) + 1
        print('\t'.join([str(path.parent), p.now, p.backend, '; note: '.join([status, *p.notes])]))
    print('# ' + ', '.join(f'{k}: {v}' for k, v in sorted(counts.items())), file=sys.stderr)

    if not (a.apply and todo):
        return
    if not a.yes and input(f'Write these {len(todo)} pyproject.toml changes, as listed? [y/N] ').strip().lower() != 'y':
        sys.exit('nothing written')
    # Checked for all before writing any: a project inside another one would make its parent look dirty.
    unchanged = {path for path, p in todo if path.read_bytes() == p.raw and git_state(path.parent) == 'clean'}
    for path, p in todo:
        if path not in unchanged:
            print(f'{path.parent}\tchanged since the report: skipped')
            continue
        path.write_bytes(p.out)
        print(f'{path.parent}\tSET {"backend minimum" if p.only_minimum else p.sid}')


if __name__ == '__main__':
    main()
