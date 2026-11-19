"""Make a release of fttune: set its version, commit, and tag vX.Y.Z. Pushing the tag builds and publishes it.

    python3 -I tuner/tools/release.py 0.2.0             then: git push origin main v0.2.0
    python3 -I tuner/tools/release.py 0.2.0 --push      pushes both itself

Refused when the working tree has changes, the branch is not main, the version comes before the present one or
is tagged already, or fttune/data lacks what the app carries (packaging/check_data.py). The present version itself
(the first release) is tagged as it is. On the tag, the GitHub workflow
(.github/workflows/release.yml) runs the tests, builds the Windows installer, the Mac app and the Linux packages,
and publishes them as the release; every fttune running then offers the update.
"""
import os
import re
import subprocess
import sys

TUNER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TUNER)
VERSION_FILE = os.path.join(TUNER, "fttune", "__init__.py")
sys.path.insert(0, TUNER)
sys.path.insert(0, os.path.join(TUNER, "packaging"))

from fttune import updates  # noqa: E402
import check_data  # noqa: E402


def git(*args):
    return subprocess.run(["git", "-C", ROOT] + list(args), check=True, capture_output=True, text=True).stdout.strip()


def main(argv):
    wanted = [a for a in argv if not a.startswith("--")]
    if len(wanted) != 1 or updates.parse_version(wanted[0]) is None or wanted[0].startswith("v"):
        raise SystemExit("usage: release.py X.Y.Z [--push]")
    version = wanted[0]
    with open(VERSION_FILE) as fh:
        source = fh.read()
    present = re.search(r'^__version__ = "([^"]+)"$', source, re.M).group(1)
    if version != present and not updates.newer(version, present):     # (the present one: tagged as it is)
        raise SystemExit("%s does not come after the present version, %s" % (version, present))
    if git("status", "--porcelain"):
        raise SystemExit("the working tree has changes: commit them first")
    if git("rev-parse", "--abbrev-ref", "HEAD") != "main":
        raise SystemExit("a release is made from main")
    if git("tag", "--list", "v" + version):
        raise SystemExit("v%s is a tag already" % version)
    missing = check_data.problems()
    if missing:
        raise SystemExit("fttune/data is not complete: %s" % "; ".join(missing))
    if version != present:
        with open(VERSION_FILE, "w") as fh:
            fh.write(re.sub(r'^__version__ = "[^"]+"$', '__version__ = "%s"' % version, source, flags=re.M))
        git("add", VERSION_FILE)
        git("commit", "-m", "chore: release v%s" % version)
    git("tag", "-a", "v" + version, "-m", "fttune %s" % version)
    if "--push" in argv:
        git("push", "origin", "main", "v" + version)
        print("pushed v%s: the release workflow builds and publishes it" % version)
    else:
        print("tagged v%s. Push it to build and publish the release:  git push origin main v%s" % (version, version))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
