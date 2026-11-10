"""Keep the boundary's Lambda-origin Deny in step with what it allows.

The AppRoleBoundary allows an application role a short list of services, and
OnlyFromLambdaCode denies those same services whenever the request does not come
from inside a Lambda - which is what stops a role with an attacker-chosen trust
policy being useful to whoever assumes it.

That Deny enumerates services rather than using '*', because 'Action: *' also
caught the KMS decrypt Lambda performs under the execution role before any
function code runs, and took the feed watchdog down. An enumerated list has an
obvious failure mode: an Allow added later and not added to the Deny is silently
unprotected. That already happened once with the log write path. This test is
what keeps the two from coming apart.
"""
import os
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(REPO, 'cloudformation', 'pipeline.yaml')

# kms is the one service deliberately left out of the Deny: the environment
# variable decryption at init carries no lambda:SourceFunctionArn, and
# CloudTrail shows it carries no kms:ViaService or encryption context either, so
# it cannot be told apart by condition. KmsOnlyTheLambdaEnvironmentKey bounds
# what that leaves open instead, and is asserted separately below.
DELIBERATELY_NOT_DENIED = {'kms'}


class _Loader(yaml.SafeLoader):
    pass


def _multi(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return {'!' + suffix: loader.construct_scalar(node)}
    if isinstance(node, yaml.SequenceNode):
        return {'!' + suffix: loader.construct_sequence(node)}
    return {'!' + suffix: loader.construct_mapping(node)}


_Loader.add_multi_constructor('', _multi)


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _services(actions):
    out = set()
    for action in actions:
        if isinstance(action, str) and ':' in action:
            out.add(action.split(':', 1)[0].lower())
    return out


class BoundaryLambdaOriginTest(unittest.TestCase):
    def setUp(self):
        with open(TEMPLATE) as handle:
            template = yaml.load(handle, Loader=_Loader)
        self.statements = \
            template['Resources']['AppRoleBoundary']['Properties']['PolicyDocument']['Statement']
        self.by_sid = {s.get('Sid'): s for s in self.statements}

    def test_every_allowed_service_is_denied_outside_lambda(self):
        deny = self.by_sid.get('OnlyFromLambdaCode')
        self.assertIsNotNone(
            deny, 'OnlyFromLambdaCode is gone from the boundary. Without it, a '
                  'role created with an attacker-chosen trust policy is usable '
                  'by whoever assumes it.')

        denied = _services(_as_list(deny.get('Action')))
        allowed = set()
        for statement in self.statements:
            if statement.get('Effect') != 'Allow':
                continue
            allowed |= _services(_as_list(statement.get('Action')))

        missing = sorted(allowed - denied - DELIBERATELY_NOT_DENIED)
        self.assertEqual(
            [], missing,
            f'the boundary allows {missing} but OnlyFromLambdaCode does not deny '
            f'them, so a principal holding one of these roles outside a Lambda '
            f'keeps those permissions. Add them to that Deny, or to '
            f'DELIBERATELY_NOT_DENIED with a reason.')

    def test_the_deny_is_conditioned_on_the_request_coming_from_lambda(self):
        deny = self.by_sid['OnlyFromLambdaCode']
        self.assertEqual(
            {'Null': {'lambda:SourceFunctionArn': 'true'}}, deny.get('Condition'),
            'OnlyFromLambdaCode must fire exactly when lambda:SourceFunctionArn '
            'is absent. Any other condition changes what it protects.')
        self.assertEqual('Deny', deny.get('Effect'))

    def test_kms_is_bounded_to_the_lambda_environment_key(self):
        # kms is excluded from the Deny above so a function can start, so this
        # is the statement that keeps the exclusion from meaning "any ciphertext
        # in the account".
        kms = self.by_sid.get('KmsOnlyTheLambdaEnvironmentKey')
        self.assertIsNotNone(
            kms, 'kms is left out of OnlyFromLambdaCode so that Lambda can '
                 'decrypt environment variables at init. Without '
                 'KmsOnlyTheLambdaEnvironmentKey that leaves kms:Decrypt open '
                 'on anything the account can decrypt.')
        self.assertEqual('Deny', kms.get('Effect'))
        self.assertIn('kms', _services(_as_list(kms.get('Action'))))
        self.assertIsNotNone(
            kms.get('NotResource'),
            'this statement has to be expressed with NotResource; with Resource '
            'it would deny the init-time decrypt as well.')
        self.assertEqual(
            {'Null': {'lambda:SourceFunctionArn': 'true'}}, kms.get('Condition'))


if __name__ == '__main__':
    unittest.main()
