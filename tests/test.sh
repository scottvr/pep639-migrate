#!/bin/sh
# Fixture tests: builds throwaway git repos in a new temp dir (left in place for inspection; the
# OS cleans it), runs the migrator dry and with --apply, and checks the results.
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd); PY=${PYTHON:-python3}; T=$(mktemp -d)
echo "fixtures in $T"
cd "$T"
mk() { mkdir -p "$1"; printf '%s\n' "$2" > "$1/pyproject.toml"; }
commit() { (cd "$1" && git init -q && git add -A && git -c user.name=t -c user.email=t@t commit -qm init); }
mk a '[build-system]
requires = ["setuptools>=61.0", "wheel"]
build-backend = "setuptools.build_meta"
[project]
name = "a"
license = {text = "MIT"}
classifiers = [
    "Programming Language :: Python :: 3",
    "License :: OSI Approved :: MIT License",
]'; commit a
mk b '[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
[project]
name = "b"
classifiers = ["License :: OSI Approved :: BSD License"]'
printf 'Redistribution and use in source and binary forms\nNeither the name of\n' > b/LICENSE; commit b
mk c '[project]
name = "c"
license = {file = "COPYING.txt"}'
printf 'GNU GENERAL PUBLIC LICENSE\n Version 3, 29 June 2007\n' > c/COPYING.txt; commit c
mk d '[project]
name = "d"'; commit d
mk e '[project]
name = "e"
license = "MIT"'; commit e
mkdir f && printf '[build-system]\r\nrequires = ["hatchling"]\r\nbuild-backend = "hatchling.build"\r\n[project]\r\nname = "f"\r\nlicense = "MIT"\r\nclassifiers = ["License :: OSI Approved :: MIT License"]\r\n' > f/pyproject.toml; commit f
mk g '[project]
name = "g"
license = {text = "MIT"}'; commit g; echo '# local edit' >> g/pyproject.toml

fail=0
check() { if eval "$2"; then echo "ok: $1"; else echo "FAIL: $1"; fail=1; fi; }
out=$($PY "$HERE/pep639_migrate.py" . 2>/dev/null)
check "GPL family needs a decision" 'echo "$out" | grep -q "c.*-only\" or \"-or-later\" is a decision"'
check "nothing declared is reported" 'echo "$out" | grep -q "d.*declares no license"'
check "already migrated" 'echo "$out" | grep -q "e.*already PEP 639"'
$PY "$HERE/pep639_migrate.py" . --map GPL-3.0=GPL-3.0-or-later --map 'License :: OSI Approved :: BSD License=BSD-3-Clause' --apply --yes >/dev/null 2>&1
check "setuptools: text + classifier" 'grep -q "^license = \"MIT\"" a/pyproject.toml && ! grep -q "License ::" a/pyproject.toml && grep -q "setuptools>=77.0" a/pyproject.toml'
check "BSD family settled by --map" 'grep -q "license = \"BSD-3-Clause\"" b/pyproject.toml && ! grep -q classifiers b/pyproject.toml && grep -q "hatchling>=1.27" b/pyproject.toml'
check "{file} -> license-files" 'grep -q "license = \"GPL-3.0-or-later\"" c/pyproject.toml && grep -q "license-files = \[\"COPYING.txt\"\]" c/pyproject.toml'
check "CRLF line endings kept" '[ "$(tr -cd "\r" < f/pyproject.toml | wc -c | tr -d " ")" = "$(wc -l < f/pyproject.toml | tr -d " ")" ] && ! grep -q "License ::" f/pyproject.toml'
check "uncommitted changes: left alone" 'grep -q "text = \"MIT\"" g/pyproject.toml'
exit $fail
