"""Hold the boundary's Lambda-origin Deny to its shape.

Outside a Lambda, a role under AppRoleBoundary is meant to be able to do exactly
one thing: decrypt with the key Lambda uses for environment variables. That one
exemption exists because Lambda performs that decryption under the execution
role before any function code runs, so lambda:SourceFunctionArn is not set and a
total deny stops the function starting - which took the feed watchdog down once.

Every assertion here is a regression test for a shape this statement actually
had and that was wrong:

  Action: '*'                       broke function init
  kms:ViaService condition          same; the request carries no ViaService
  enumerated service list           left kms:* open, and drifted from the Allows
  kms:* on the permitted key        full KMS on a key every function shares
  key ARN as a free-form parameter  could aim the exemption at another key
  exemption bounded by key only     aws/lambda is one key shared by every
                                    function in the account, so scoping to it
                                    still permitted reading other projects'
                                    environment variables
  exemption bounded by context only the context is supplied by the caller, so
                                    it can be claimed over an attacker's own
                                    CMK, and left every other key reachable
"""
import os
import re
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(REPO, 'cloudformation', 'pipeline.yaml')
FROM_LAMBDA_ONLY = {'Null': {'lambda:SourceFunctionArn': 'true'}}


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


def _tagged(node, tag):
    """Value of an intrinsic such as !Sub. The yaml multi-constructor keeps the
    tag's own '!', so a !Sub node arrives keyed '!!Sub'; normalise rather than
    guess which form it is."""
    if not isinstance(node, dict):
        return None
    for key, value in node.items():
        if str(key).lstrip('!').lower() == tag.lower():
            return value
    return None


class BoundaryLambdaOriginTest(unittest.TestCase):
    def setUp(self):
        with open(TEMPLATE) as handle:
            self.template = yaml.load(handle, Loader=_Loader)
        statements = (self.template['Resources']['AppRoleBoundary']
                      ['Properties']['PolicyDocument']['Statement'])
        self.by_sid = {s.get('Sid'): s for s in statements}

    def test_outside_lambda_everything_is_denied_but_one_action(self):
        deny = self.by_sid.get('OnlyFromLambdaCode')
        self.assertIsNotNone(
            deny, 'OnlyFromLambdaCode is gone. Without it, a role created with '
                  'an attacker-chosen trust policy is usable by whoever '
                  'assumes it.')
        self.assertEqual('Deny', deny.get('Effect'))
        self.assertEqual(FROM_LAMBDA_ONLY, deny.get('Condition'))
        self.assertEqual('*', deny.get('Resource'))

        # NotAction, not Action: the deny has to be total so it cannot drift
        # from the Allow statements above it. An enumerated Action list stopped
        # protecting logs the moment logs were added to the Allows.
        self.assertIsNone(
            deny.get('Action'),
            'this must be expressed with NotAction. An Action list only covers '
            'what it enumerates, and silently stops protecting any permission '
            'added to the boundary later.')
        self.assertEqual(
            ['kms:Decrypt'], _as_list(deny.get('NotAction')),
            'kms:Decrypt is the only exemption that belongs here, and it is '
            'required: Lambda decrypts environment variables under the '
            'execution role before any function code runs. Anything else '
            'exempted is a permission a principal outside Lambda keeps.')

    def test_the_exempt_decrypt_is_bounded_to_the_lambda_environment_key(self):
        # Needed in addition to the context bound below, not instead of it: the
        # encryption context is caller-supplied, so on its own it can be claimed
        # over a key the caller controls. Proven by probe - an attacker CMK with
        # a matching context is denied only while this statement exists.
        kms = self.by_sid.get('KmsDecryptOnlyTheLambdaEnvironmentKey')
        self.assertIsNotNone(
            kms, 'without this, the encryption-context bound alone lets a '
                 "caller decrypt under its own CMK by claiming this project's "
                 'context, and reaches every other key in the account.')
        self.assertEqual('Deny', kms.get('Effect'))
        self.assertEqual(
            ['kms:Decrypt'], _as_list(kms.get('Action')),
            'kms:* here would leave every KMS action available on that key.')
        self.assertEqual(FROM_LAMBDA_ONLY, kms.get('Condition'))
        self.assertIsNone(
            kms.get('Resource'),
            'this has to be NotResource; with Resource it would deny the '
            'init-time decrypt as well and stop functions starting.')
        not_resource = _as_list(kms.get('NotResource'))
        self.assertEqual(1, len(not_resource))
        built = _tagged(not_resource[0], 'Sub')
        self.assertIsNotNone(
            built, 'the key ARN must be built with !Sub from the stack.')
        for required in ('${AWS::Region}', '${AWS::AccountId}',
                         '${LambdaEnvironmentKeyId}'):
            self.assertIn(
                required, built,
                f'the ARN must derive {required} from the stack. Without the '
                f'key id it degenerates to something like key/*, which permits '
                f'every key in the account and is no bound at all.')
        self.assertFalse(
            built.rstrip().endswith('key/*'),
            'key/* is every key in the account, which defeats this statement.')

    def test_the_key_parameter_cannot_name_a_key_elsewhere(self):
        spec = self.template['Parameters']['LambdaEnvironmentKeyId']
        pattern = spec.get('AllowedPattern', '')
        self.assertTrue(pattern, 'LambdaEnvironmentKeyId needs an AllowedPattern.')
        compiled = re.compile(pattern)
        self.assertIsNotNone(
            compiled.fullmatch(str(spec['Default'])),
            'the pattern rejects its own Default.')
        for hostile in ['*', '?', '.*', '../x', 'alias/aws/lambda',
                        'arn:aws:kms:us-east-1:111122223333:key/'
                        'a2d3368a-c5ac-452d-9d37-a67938a7a3c4']:
            self.assertIsNone(
                compiled.fullmatch(hostile),
                f'LambdaEnvironmentKeyId accepts {hostile!r}, which would let '
                f'the exemption point at a key this project does not own.')

    def test_the_exempt_decrypt_is_bounded_to_our_own_functions(self):
        kms = self.by_sid.get('KmsDecryptOnlyOurOwnEnvironmentVariables')
        self.assertIsNotNone(
            kms, 'kms:Decrypt is exempted from the deny above, so without this '
                 'statement it applies to anything decryptable.')
        self.assertEqual('Deny', kms.get('Effect'))
        self.assertEqual(
            ['kms:Decrypt'], _as_list(kms.get('Action')),
            'kms:* here would leave every KMS action available.')

        condition = kms.get('Condition') or {}
        self.assertEqual(
            FROM_LAMBDA_ONLY['Null'], condition.get('Null'),
            'this must apply only when the request is not from a Lambda.')

        # Bounding by key is not enough: aws/lambda is a single key shared by
        # every function in the account, so a key-scoped exemption still
        # permits decrypting other projects' environment variables. Lambda
        # passes an encryption context naming the function, and the context is
        # cryptographically bound to the ciphertext, so this is what limits the
        # exemption to this project.
        patterns = _as_list(
            (condition.get('StringNotLike') or {})
            .get('kms:EncryptionContext:aws:lambda:FunctionArn'))
        self.assertTrue(
            patterns,
            'the exemption must be bounded by '
            'kms:EncryptionContext:aws:lambda:FunctionArn. Bounding it by key '
            "alone permits reading any other function's environment variables, "
            'because aws/lambda is shared account-wide.')
        for pattern in patterns:
            built = _tagged(pattern, 'Sub')
            self.assertIsNotNone(
                built, 'the function ARN pattern must be built with !Sub from '
                       'the stack, not written literally.')
            for required in ('${AWS::Region}', '${AWS::AccountId}'):
                self.assertIn(required, built,
                              f'the pattern must derive {required} from the stack.')
            self.assertIn(
                'function:la-marzocco-dashboard-', built,
                'the pattern must name this project\'s functions; a broader one '
                'would re-admit other projects\' environment variables.')
            self.assertNotIn(
                'function:*', built,
                'a bare function wildcard defeats the whole condition.')


if __name__ == '__main__':
    unittest.main()
