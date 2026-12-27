"""PEP 639's conversion rules, one test per rule. Run: python -m unittest discover tests

Fixtures go in new temp directories, left in place for inspection; the OS cleans them.
"""
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import pep639_migrate as m  # noqa: E402

OSI = m.OSI
MIT = ('Permission is hereby granted, free of charge, to any person obtaining a copy\nof this software. The above '
       'copyright notice and this permission\nnotice shall be included in all copies.')
APACHE = 'Apache License\n   Version 2.0, January 2004'
BSD2 = 'Redistribution and use in source and binary forms, with or without modification'
BSD3 = BSD2 + '\nNeither the\nname of the copyright holder'
GPL3 = 'GNU GENERAL PUBLIC LICENSE\n  Version 3, 29 June 2007'
LGPL3 = 'GNU LESSER GENERAL PUBLIC LICENSE\n  Version 3, 29 June 2007'
ISC = 'Permission to use, copy, modify, and/or distribute this software for any purpose with or without fee is hereby granted'
# PEP 639, "Mapping License Classifiers to SPDX Identifiers": MUST NOT be inferred automatically.
PEP_AMBIGUOUS = [OSI + c for c in (
    'Academic Free License (AFL)', 'Apache Software License', 'Apple Public Source License', 'Artistic License',
    'BSD License', 'GNU Affero General Public License v3', 'GNU Free Documentation License (FDL)',
    'GNU General Public License (GPL)', 'GNU General Public License v2 (GPLv2)',
    'GNU General Public License v3 (GPLv3)', 'GNU Lesser General Public License v2 (LGPLv2)',
    'GNU Lesser General Public License v2 or later (LGPLv2+)', 'GNU Lesser General Public License v3 (LGPLv3)',
    'GNU Library or Lesser General Public License (LGPL)')]


def project(body, files=None, requires='["setuptools>=61"]', backend='setuptools.build_meta', tail=''):
    d = Path(tempfile.mkdtemp(prefix='pep639-'))
    (d / 'pyproject.toml').write_text(
        f'[build-system]\nrequires = {requires}\nbuild-backend = "{backend}"\n\n[project]\nname = "x"\nversion = "1"\n{body}\n{tail}')
    for name, text in (files or {}).items():
        (d / name).write_text(text)
    return d / 'pyproject.toml'


def cl(*names):
    return 'classifiers = [\n' + ''.join(f'    "{n}",\n' for n in names) + ']'


class Case(unittest.TestCase):
    def gives(self, sid, body, files=None, maps=None, **kw):
        p = m.plan(project(body, files, **kw), maps or {})
        self.assertEqual((p.sid, p.why), (sid, ''))
        return p, tomllib.loads(p.out.decode())

    def stops(self, text, body, files=None, maps=None, unlicensed=None, **kw):
        p = m.plan(project(body, files, **kw), maps or {}, unlicensed)
        self.assertIsNone(p.out)
        self.assertIn(text, p.why)
        return p


class Classifiers(Case):
    def test_every_pypi_classifier_is_in_exactly_one_table(self):
        live = set((HERE / 'license-classifiers.txt').read_text().splitlines())
        self.assertEqual(live, set(m.CERTAIN) | set(m.AMBIGUOUS))
        self.assertFalse(set(m.CERTAIN) & set(m.AMBIGUOUS))

    def test_every_id_is_valid_and_current(self):
        for sid in [*m.CERTAIN.values(), *(o for options in m.AMBIGUOUS.values() for o in options)]:
            self.assertEqual(m.spdx(sid), sid)
            self.assertEqual(m.deprecated_in(sid), [])

    def test_certain_ones_convert(self):
        for c, sid in m.CERTAIN.items():
            with self.subTest(c):
                self.gives(sid, cl(c))

    def test_ambiguous_ones_never_convert_alone_even_with_a_license_file(self):
        self.assertLessEqual(set(PEP_AMBIGUOUS), set(m.AMBIGUOUS))
        for c in m.AMBIGUOUS:
            for files in ({}, {'LICENSE': APACHE}, {'LICENSE': BSD3}):
                with self.subTest(c, files=files):
                    self.stops('--map', cl(c), files)

    def test_license_file_suggests_the_map(self):
        self.stops(f"--map '{OSI}BSD License=BSD-3-Clause'", cl(OSI + 'BSD License'), {'LICENSE': BSD3})

    def test_map_settles(self):
        self.gives('BSD-3-Clause', cl(OSI + 'BSD License'), {'LICENSE': BSD3}, {OSI + 'BSD License': 'BSD-3-Clause'})
        self.gives('LGPL-3.0-only', cl(OSI + 'GNU Lesser General Public License v3 (LGPLv3)'),
                   {'COPYING': GPL3, 'COPYING.LESSER': LGPL3},
                   {OSI + 'GNU Lesser General Public License v3 (LGPLv3)': 'LGPL-3.0-only'})

    def test_map_contradicting_the_license_file_stops(self):
        self.stops('reads as BSD-2-Clause', cl(OSI + 'BSD License'), {'LICENSE': BSD2}, {OSI + 'BSD License': 'BSD-3-Clause'})

    def test_several_classifiers_are_never_combined(self):
        both = [OSI + 'MIT License', OSI + 'Mozilla Public License 2.0 (MPL 2.0)']
        self.stops('AND or OR', cl(*both))
        self.gives('MIT OR MPL-2.0', cl(*both), maps={' + '.join(sorted(both)): 'MIT OR MPL-2.0'})

    def test_parent_classifier_is_ignored_with_a_note(self):
        p, _ = self.gives('MIT', cl('License :: OSI Approved', OSI + 'MIT License'))
        self.assertIn('parent', p.notes[0])

    def test_declared_license_is_kept_whatever_the_file_says(self):
        p, _ = self.gives('MIT', cl(OSI + 'MIT License'), {'LICENSE': APACHE})
        self.assertIn('reads as Apache-2.0', p.notes[0])


class Declarations(Case):
    def test_text(self):
        self.gives('MIT', 'license = {text = "mit"}')
        self.stops('not an SPDX expression', 'license = {text = "Apache 2"}')
        self.gives('Apache-2.0', 'license = {text = "Apache 2"}', maps={'Apache 2': 'Apache-2.0'})
        self.stops('whole license text (reads as MIT)', f'license = {{text = """{MIT}"""}}')

    def test_malformed_declarations(self):
        for table in ('{text = "MIT", file = "LICENSE"}', '{}', '{name = "MIT"}'):
            self.stops('exactly one key', f'license = {table}', {'LICENSE': MIT})
        for empty in ('""', '{text = " "}'):
            self.stops('is empty', f'license = {empty}', {'LICENSE': MIT})

    def test_license_expression_spec_examples(self):
        for good in ('MIT AND (Apache-2.0 OR BSD-2-Clause)', 'LicenseRef-Special-License OR CC0-1.0 OR Unlicense',
                     'GPL-3.0-only WITH Classpath-Exception-2.0 OR BSD-3-Clause'):
            self.assertTrue(m.spdx(good))
        for bad in ('Use-it-after-midnight', 'Apache-2.0 OR 2-BSD-Clause', 'LicenseRef-License with spaces',
                    'LicenseRef-License_with_underscores'):
            self.assertIsNone(m.spdx(bad))

    def test_deprecated_ids(self):
        self.stops('deprecated', 'license = {text = "GPL-3.0"}')
        self.gives('GPL-3.0-only', 'license = {text = "GPL-3.0"}', maps={'GPL-3.0': 'GPL-3.0-only'})
        p = m.plan(project('license = "GPL-3.0"', requires='["setuptools>=77"]'), {})
        self.assertTrue(p.done and 'deprecated' in p.notes[0])
        self.gives('gpl-3.0', 'license = "gpl-3.0"')    # only the minimum changes

    def test_string_with_classifiers(self):
        self.stops('sources disagree', 'license = "MIT"\n' + cl(OSI + 'Mozilla Public License 2.0 (MPL 2.0)'))
        self.stops('sources disagree', 'license = "MIT"\n' + cl(OSI + 'BSD License'))
        self.gives('MIT OR Apache-2.0', 'license = "MIT OR Apache-2.0"\n' + cl(OSI + 'MIT License', OSI + 'Apache Software License'))

    def test_two_license_files(self):
        files = {'LICENSE-APACHE': APACHE, 'LICENSE-MIT': MIT}
        self.stops("--map 'Apache-2.0 + MIT=", '', files)
        self.gives('Apache-2.0 OR MIT', '', files, {'Apache-2.0 + MIT': 'Apache-2.0 OR MIT'})
        self.stops('MIT + unrecognized: edit by hand', '', {'LICENSE': MIT, 'LICENSE-OTHER': 'be excellent'},
                   {'MIT + unrecognized': 'MIT'})

    def test_unlicensed_never_overrides_a_license_file(self):
        self.stops('not recognized', '', {'LICENSE': 'be excellent'}, unlicensed='MIT')
        self.assertEqual(m.plan(project(''), {}, 'MIT').sid, 'MIT')

    def test_license_wording(self):
        for text, want in ((MIT, ['MIT']), (BSD2, ['BSD-2-Clause']), (BSD3, ['BSD-3-Clause']), (ISC, ['0BSD']),
                           (ISC + ', provided that the above copyright notice', ['ISC']),
                           (BSD2 + ' All advertising materials mentioning', []),
                           ('Boost Software License - Version 1.0 - Permission is hereby granted, free of charge, to any '
                            'person or organization obtaining a copy', ['BSL-1.0'])):
            self.assertEqual(m.read_license_text(text), want)


class LicenseFiles(Case):
    def test_file_table(self):
        _, d = self.gives('MIT', 'license = {file = "LICENSE"}', {'LICENSE': MIT})
        self.assertEqual(d['project']['license-files'], ['LICENSE'])

    def test_notices_shipped_by_default_are_kept(self):
        _, d = self.gives('MIT', 'license = {file = "LICENSE"}', {'LICENSE': MIT, 'NOTICE': 'n', 'AUTHORS.md': 'a'})
        self.assertEqual(d['project']['license-files'], ['LICENSE', 'AUTHORS.md', 'NOTICE'])

    def test_bad_paths(self):
        self.stops('does not exist', 'license = {file = "NOPE"}\n' + cl(OSI + 'MIT License'))
        self.stops('not allowed', 'license = {file = "../LICENSE"}')
        self.stops('not allowed', 'license = {file = "MY LICENSE"}', {'MY LICENSE': MIT})

    def test_tool_setuptools_license_files(self):
        tail = '[tool.setuptools]\nlicense-files = ["LICENSE"]\n'
        self.stops('merge them', 'license = {file = "LICENSE"}', {'LICENSE': MIT}, tail=tail)
        self.gives('MIT', 'license = {text = "MIT"}', {'LICENSE': MIT}, tail=tail)


class Minimum(Case):
    def test_requirements(self):
        for old, new in (
                ('setuptools', 'setuptools>=77.0'), ('setuptools>=61', 'setuptools>=77.0'),
                ('setuptools>=77', None), ('setuptools>=77.0.3', None), ('setuptools==80.9.0', None), ('setuptools>77', None),
                ('setuptools>=61,<81', 'setuptools>=77.0,<81'), ('setuptools>=61,!=70.1', 'setuptools>=77.0'),
                ('setuptools[core]>=61; python_version >= "3.8"', 'setuptools[core]>=77.0; python_version >= "3.8"')):
            with self.subTest(old):
                self.assertEqual(m.raise_minimum(old, '77.0'), new)
        self.assertEqual(m.raise_minimum('hatchling~=1.5', '1.27'), 'hatchling>=1.27,==1.*')

    def test_limits_that_rule_it_out(self):
        for req in ('setuptools>=61,<77', 'setuptools==68.0', 'setuptools~=68.0', 'setuptools==76.*'):
            with self.subTest(req):
                self.stops('rules out every version', 'license = {text = "MIT"}', requires=f'["{req}"]')

    def test_similar_names_are_left_alone(self):
        _, d = self.gives('MIT', 'license = {text = "MIT"}', requires='["setuptools_scm>=8", "setuptools-rust", "setuptools>=61"]')
        self.assertEqual(d['build-system']['requires'], ['setuptools_scm>=8', 'setuptools-rust', 'setuptools>=77.0'])

    def test_new_form_with_an_old_minimum(self):
        p, _ = self.gives('MIT', 'license = "MIT"')
        self.assertTrue(p.only_minimum)
        self.assertTrue(m.plan(project('license = "MIT"', requires='["setuptools>=77"]'), {}).done)

    def test_unknown_backend_is_reported(self):
        p, _ = self.gives('MIT', 'license = {text = "MIT"}', requires='["maturin>=1"]', backend='maturin')
        self.assertIn('check that your maturin', p.notes[0])


class Layout(Case):
    def test_comments_survive(self):
        p, _ = self.gives('MIT', 'classifiers = [\n    # languages\n    "Programming Language :: Python",  # yes\n'
                          f'    "{OSI}MIT License",\n    "Topic :: Utilities",\n]  # end')
        for kept in ('# languages', '# yes', '# end'):
            self.assertIn(kept, p.out.decode())

    def test_layouts_convert_or_stop_but_never_corrupt(self):
        for tail in ('[project.urls]\nHome = "https://x"\n[project.license]\ntext = "MIT"\n',
                     '[project.license]\ntext = "MIT"\n[project.urls]\nHome = "https://x"\n',
                     '[tool.a]\nb = 1\n[project.license]\ntext = "MIT"\n[tool.c]\nd = 2\n'):
            with self.subTest(tail):
                p = m.plan(project('', tail=tail), {})
                if p.out is None:
                    self.assertIn('edit by hand', p.why)
                else:
                    d = tomllib.loads(p.out.decode())
                    self.assertEqual(d['project']['license'], 'MIT')
        _, d = self.gives('MIT', 'license.text = "MIT"')
        self.assertEqual(d['project']['version'], '1')
        _, d = self.gives('MIT', cl(OSI + 'MIT License'), tail='[project.urls]\nHome = "https://x"\n')
        self.assertEqual(d['project']['urls'], {'Home': 'https://x'})


class CommandLine(unittest.TestCase):
    def test_project_inside_a_project(self):
        outer = project('license = {text = "MIT"}')
        inner = outer.parent / 'pkg' / 'pyproject.toml'
        inner.parent.mkdir()
        inner.write_bytes(outer.read_bytes())
        for args in (['init', '-q'], ['add', '-A'], ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'i']):
            subprocess.run(['git', '-C', str(outer.parent), *args], check=True, capture_output=True)
        r = subprocess.run([sys.executable, str(HERE.parent / 'pep639_migrate.py'), str(outer.parent), '--apply', '--yes'],
                           capture_output=True, text=True)
        self.assertNotIn('skipped', r.stdout)
        for path in (outer, inner):
            self.assertEqual(tomllib.loads(path.read_text())['project']['license'], 'MIT')

    def test_odd_values_do_not_abort_the_run(self):
        for body, req in (('license = {text = 5}', 'setuptools'), ('license = {text = "MIT"}', 'setuptools===abc')):
            p = m.plan(project(body, requires=f'["{req}"]'), {})
            self.assertIn('edit by hand', p.why)
            self.assertIsNone(p.out)

    def test_apply_needs_confirmation_and_a_tracked_file(self):
        path = project('license = {text = "MIT"}')
        before, d = path.read_bytes(), path.parent

        def run(*args):
            return subprocess.run([sys.executable, str(HERE.parent / 'pep639_migrate.py'), str(d), *args],
                                  capture_output=True, text=True, stdin=subprocess.DEVNULL)

        def git(*args):
            subprocess.run(['git', '-C', str(d), '-c', 'user.name=t', '-c', 'user.email=t@t', *args], check=True, capture_output=True)
        git('init', '-q')
        (d / '.gitignore').write_text('pyproject.toml\n')
        git('add', '.gitignore')
        git('commit', '-qm', 'init')
        self.assertIn('not tracked by git', run('--apply', '--yes').stdout)
        git('add', '-f', 'pyproject.toml')
        git('commit', '-qm', 'track')
        self.assertIn('asks for confirmation', run('--apply').stderr)
        self.assertEqual(path.read_bytes(), before)
        self.assertIn('SET MIT', run('--apply', '--yes').stdout)
        self.assertEqual(tomllib.loads(path.read_text())['project']['license'], 'MIT')
        self.assertIn('deprecated', run('--map', 'x=GPL-3.0').stderr)


if __name__ == '__main__':
    unittest.main()
