"""Every path the pipeline reads out of BuildOutput must be shipped as an artifact.

buildspec.yml used to ship '**/*', which shipped the whole workspace and made
this impossible to get wrong. Narrowing it to the paths that are actually
consumed was right, but it turned a class of mistake from impossible into silent:
the build still succeeds, and the Deploy stage fails afterwards complaining about
the artifact rather than about the file nobody listed.

That has already nearly happened twice - once when the glob was narrowed to three
paths, and again when TemplateConfiguration added a fourth consumer. So the
relationship is asserted rather than remembered.

Deliberately checked by parsing both files rather than by hardcoding a list: a
list here would be a third place to keep in sync, and the thing most likely to
drift.
"""
import os
import re
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILDSPEC = os.path.join(REPO, "buildspec.yml")
PIPELINE = os.path.join(REPO, "cloudformation", "pipeline.yaml")


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_multi_constructor("", lambda loader, suffix, node: None)


def _artifact_paths():
    with open(BUILDSPEC) as handle:
        spec = yaml.load(handle, Loader=_Loader)
    files = spec["artifacts"]["files"]
    return [str(f) for f in files]


def _consumed_paths():
    """Every BuildOutput::<path> the pipeline template refers to."""
    with open(PIPELINE) as handle:
        body = handle.read()
    return sorted(set(re.findall(r"BuildOutput::([^\s'\"]+)", body)))


class ArtifactContractTest(unittest.TestCase):
    def test_every_consumed_path_is_shipped(self):
        shipped = _artifact_paths()
        consumed = _consumed_paths()
        self.assertTrue(consumed, "no BuildOutput:: references found; check the regex")
        for path in consumed:
            self.assertIn(
                path, shipped,
                "%s is read from BuildOutput but not listed in buildspec.yml "
                "artifacts; CreateChangeSet will fail after a successful build"
                % path,
            )

    def test_the_glob_has_not_been_restored(self):
        """'**/*' would ship the credentials-bearing workspace again."""
        self.assertNotIn("**/*", _artifact_paths())

    def test_the_two_lambda_bundles_are_shipped(self):
        """Not referenced as BuildOutput:: paths: the updater reads them by name
        after extracting the artifact, so the regex above cannot see them."""
        shipped = _artifact_paths()
        for name in ("lambda-deployment-package.zip", "log-api-package.zip"):
            self.assertIn(name, shipped)

    def test_the_bundles_the_buildspec_ships_are_ones_it_builds(self):
        """A listed artifact that is never produced is a silent empty upload."""
        with open(BUILDSPEC) as handle:
            body = handle.read()
        for name in ("lambda-deployment-package.zip", "log-api-package.zip"):
            self.assertRegex(
                body, r"zip[^\n]*%s" % re.escape(name),
                "%s is listed as an artifact but the buildspec never builds it" % name,
            )


if __name__ == "__main__":
    unittest.main()
