"""No Lambda in this stack may be handed a secret value in its environment.

Lambda decrypts a function's environment variables at init using the execution
role, before any function code runs, so lambda:SourceFunctionArn is not set and
the permissions boundary cannot deny that read. Anything holding one of these
roles outside a Lambda can therefore recover every environment variable. Secret
*names* are fine there; secret *values* are not, and belong in Secrets Manager,
which the boundary does protect.

This caught ORIGIN_VERIFY, which held the origin-verify value directly and would
have become a live exposure the moment the grinder feature flag was turned on.
"""
import os
import re
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(REPO, 'cloudformation', 'main.yaml')

# Custom resources that return a generated secret as an attribute. An
# environment variable must never be set from one of these.
SECRET_BEARING_ATTRIBUTES = ('OriginVerify.Value',)


class _Loader(yaml.SafeLoader):
    pass


def _multi(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return {'!' + suffix: loader.construct_scalar(node)}
    if isinstance(node, yaml.SequenceNode):
        return {'!' + suffix: loader.construct_sequence(node)}
    return {'!' + suffix: loader.construct_mapping(node)}


_Loader.add_multi_constructor('', _multi)


def _flatten(node):
    """Every scalar anywhere under this node, with intrinsics rendered as text
    so a !GetAtt or !Sub can be matched on."""
    out = []
    if isinstance(node, dict):
        for key, value in node.items():
            tag = str(key).lstrip('!')
            if tag in ('GetAtt', 'Sub', 'Ref', 'If', 'Join') and isinstance(value, str):
                out.append(value)
            else:
                out.extend(_flatten(value))
    elif isinstance(node, list):
        for item in node:
            out.extend(_flatten(item))
    elif isinstance(node, str):
        out.append(node)
    return out


class LambdaEnvironmentTest(unittest.TestCase):
    def setUp(self):
        with open(TEMPLATE) as handle:
            self.template = yaml.load(handle, Loader=_Loader)
        self.functions = {
            name: body for name, body in (self.template.get('Resources') or {}).items()
            if body.get('Type') == 'AWS::Lambda::Function'}

    def test_there_are_functions_to_check(self):
        # Otherwise a broken walk would make everything below vacuous.
        self.assertGreaterEqual(len(self.functions), 4, self.functions.keys())

    def test_no_environment_variable_is_set_from_a_generated_secret(self):
        for name, body in self.functions.items():
            env = ((body.get('Properties') or {}).get('Environment') or {})
            for key, value in (env.get('Variables') or {}).items():
                rendered = ' '.join(_flatten(value))
                for attribute in SECRET_BEARING_ATTRIBUTES:
                    self.assertNotIn(
                        attribute, rendered,
                        f'{name} sets {key} from {attribute}, which puts a '
                        f'secret value in a Lambda environment variable. The '
                        f'permissions boundary cannot protect it there - pass '
                        f'the name of a Secrets Manager secret instead and read '
                        f'it at run time.')

    def test_the_log_api_is_given_a_secret_name(self):
        env = (self.functions['EspressoLogFunction']['Properties']
               ['Environment']['Variables'])
        self.assertIn(
            'ORIGIN_VERIFY_SECRET_NAME', env,
            'the log API needs the name of the origin-verify secret.')
        self.assertNotIn(
            'ORIGIN_VERIFY', env,
            'ORIGIN_VERIFY held the value itself; it must not come back.')

    def test_names_that_look_like_secret_values_are_not_passed(self):
        # A weaker net for the general case: a literal long opaque string in an
        # environment variable is almost certainly a secret rather than a name.
        opaque = re.compile(r'^[A-Za-z0-9_\-]{32,}$')
        for name, body in self.functions.items():
            for key, value in (((body.get('Properties') or {}).get('Environment') or {})
                               .get('Variables') or {}).items():
                if isinstance(value, str):
                    self.assertIsNone(
                        opaque.match(value),
                        f'{name} sets {key} to a long literal string, which '
                        f'looks like a secret value rather than a reference.')


if __name__ == '__main__':
    unittest.main()
