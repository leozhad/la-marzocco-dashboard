"""The pipeline template is too big to deploy inline, and must stay staged in S3.

cloudformation/pipeline.yaml passed CloudFormation's 51,200 byte inline limit at
some point and nobody noticed, because the error names the request rather than
the file: every run of deploy-pipeline.sh failed with "template body is too long"
and deployed nothing. The script now uploads the template and deploys it by URL.

The failure mode this guards is a return to --template-body - which would work
again the moment the template shrank below the limit, and break again silently
the next time it grew.
"""
import os
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO, "deploy-pipeline.sh")
TEMPLATE = os.path.join(REPO, "cloudformation", "pipeline.yaml")

# CloudFormation's documented limits for the same template by two routes.
INLINE_LIMIT = 51200
S3_LIMIT = 1048576


def _script():
    with open(SCRIPT) as handle:
        return handle.read()


def _code():
    """The script with comment lines removed.

    The comments here deliberately name --template-body to explain why it is not
    used, so a check for that flag has to look at what executes, not at prose
    about it.
    """
    lines = []
    for line in _script().split("\n"):
        if line.lstrip().startswith("#"):
            continue
        lines.append(line)
    return "\n".join(lines)


class PipelineDeployTest(unittest.TestCase):
    def test_the_template_really_is_over_the_inline_limit(self):
        """If this ever fails, the S3 path is no longer load-bearing - but do not
        remove it, because the template crossing back is what caused the bug."""
        size = os.path.getsize(TEMPLATE)
        self.assertGreater(
            size, INLINE_LIMIT,
            "pipeline.yaml is %d bytes, now under the inline limit" % size)
        self.assertLess(size, S3_LIMIT, "over the S3 limit; needs nested stacks")

    def test_no_stack_operation_passes_the_template_inline(self):
        body = _code()
        for match in re.finditer(r"--template-body", body):
            self.fail("deploy-pipeline.sh passes --template-body at offset %d; "
                      "the template is over the inline limit" % match.start())

    def test_both_stack_operations_deploy_by_url(self):
        body = _code()
        for verb in ("create-stack", "update-stack"):
            self.assertRegex(
                body, r"%s(?:.|\n)*?--template-url" % re.escape(verb),
                "%s does not pass --template-url" % verb)

    def test_the_limits_in_the_script_match_cloudformation(self):
        body = _script()
        self.assertIn("MAX_INLINE_BYTES=%d" % INLINE_LIMIT, body)
        self.assertIn("MAX_S3_BYTES=%d" % S3_LIMIT, body)

    def test_the_upload_is_encrypted_and_content_addressed(self):
        body = _code()
        self.assertIn("--server-side-encryption", body)
        self.assertIn("shasum", body,
                      "the key should carry a content hash so concurrent "
                      "deploys cannot overwrite each other mid-deploy")

    def test_the_uploaded_template_is_validated_not_the_local_one(self):
        """A truncated upload should be caught before it becomes a stack op."""
        body = _code()
        self.assertRegex(body, r"validate-template(?:.|\n)*?--template-url")

    def test_no_bucket_is_created_by_the_script(self):
        """Infrastructure comes from CloudFormation; a script-made bucket would
        be unversioned and unencrypted, and outside the template that owns it."""
        body = _code()
        for forbidden in ("s3api create-bucket", "s3 mb"):
            self.assertNotIn(forbidden, body)


if __name__ == "__main__":
    unittest.main()
