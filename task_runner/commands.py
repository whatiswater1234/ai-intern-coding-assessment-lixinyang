"""Fixed task entry points. This file is launched in the copied source directory."""

import ast
import json
import os
from pathlib import Path
import signal
import sys
from threading import Thread
import tokenize
import unittest
from zipfile import ZIP_DEFLATED, ZipFile


def lint():
    issues = 0
    for path in sorted(Path(".").rglob("*.py")):
        try:
            with tokenize.open(path) as source:
                contents = source.read()
            ast.parse(contents, filename=str(path))
        except (SyntaxError, UnicodeError) as error:
            print(f"{path}: {error}", file=sys.stderr)
            issues += 1
            continue
        for line_number, line in enumerate(contents.splitlines(), 1):
            if line.endswith((" ", "\t")):
                print(f"{path}:{line_number}: trailing whitespace", file=sys.stderr)
                issues += 1
    print(f"Lint finished with {issues} issue(s)")
    return int(issues > 0)


def test():
    # Only the already approved source is added, after Python starts in isolated mode.
    sys.path.insert(0, str(Path.cwd()))
    suite = unittest.defaultTestLoader.discover("tests")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    passed = result.wasSuccessful() and result.testsRun > 0
    report = {
        "tests": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "successful": passed,
    }
    Path("output").mkdir(exist_ok=True)
    Path("output/test-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if passed else 1


def build():
    sources = sorted(Path("src").rglob("*.py"))
    if not sources:
        print("No Python files found in src/", file=sys.stderr)
        return 1
    for path in sources:
        compile(path.read_bytes(), str(path), "exec")
    Path("output").mkdir(exist_ok=True)
    with ZipFile("output/build.zip", mode="w", compression=ZIP_DEFLATED) as archive:
        for path in sources:
            archive.write(path, path.as_posix())
    print(f"Packaged {len(sources)} file(s)")
    return 0


def watch_parent():
    # On Linux the service retains the write end until it finishes cleaning up.
    if os.read(0, 1) == b"":
        os.killpg(os.getpgrp(), signal.SIGKILL)


if __name__ == "__main__":
    # The service opens this gate only after the process tree is registered.
    if os.read(0, 1) != b"1":
        sys.exit(125)
    if os.name == "posix":
        Thread(target=watch_parent, daemon=True).start()
    commands = {"lint": lint, "test": test, "build": build}
    print(f"Running {sys.argv[1]}")
    sys.exit(commands[sys.argv[1]]())
