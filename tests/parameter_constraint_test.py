"""Guard against a template parameter widening an IAM policy.

Several parameters are interpolated into IAM Resource ARNs, NotResource lists,
Condition values and PermissionsBoundary. A '*' or '?' in such a value widens
the policy it lands in - a '*' for DomainName expands the DNS condition to
["*", "*.*"], which matches every record in every hosted zone - and a value of
the wrong case can break a case-sensitive condition instead.

The first version of this check only asserted that an AllowedPattern existed,
which a pattern of '.*' would have satisfied while allowing exactly the values
it was meant to stop. So it now tests what each pattern actually does: every
parameter that reaches an authorization decision must reject wildcards, and must
still accept the value the template ships with.
"""
import os
import re
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATES = [
    os.path.join(REPO, 'cloudformation', 'pipeline.yaml'),
    os.path.join(REPO, 'cloudformation', 'main.yaml'),
]

# Fields whose content decides what a principal may do.
AUTHORIZATION_FIELDS = ('Resource', 'NotResource', 'Condition', 'PermissionsBoundary')

# Values that would widen a policy, or quietly break a case-sensitive condition.
HOSTILE = ['*', '?', '**', '.*', '*.*', '/*', 'a*', '*a']


class _Loader(yaml.SafeLoader):
    pass


def _multi(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return {'!' + suffix: loader.construct_scalar(node)}
    if isinstance(node, yaml.SequenceNode):
        return {'!' + suffix: loader.construct_sequence(node)}
    return {'!' + suffix: loader.construct_mapping(node)}


_Loader.add_multi_constructor('', _multi)


def _referenced_params(node, out):
    """Parameter names reached by !Sub or !Ref anywhere under this subtree."""
    if isinstance(node, dict):
        for key, value in node.items():
            tag = '!' + str(key).lstrip('!')
            if tag == '!Sub' and isinstance(value, str):
                out.update(re.findall(r'\$\{([A-Za-z][A-Za-z0-9]*)\}', value))
            elif tag == '!Ref' and isinstance(value, str):
                out.add(value)
            else:
                _referenced_params(value, out)
    elif isinstance(node, list):
        for item in node:
            _referenced_params(item, out)


def _authorization_subtrees(node, out):
    if isinstance(node, dict):
        for key, value in node.items():
            if key in AUTHORIZATION_FIELDS:
                out.append(value)
            _authorization_subtrees(value, out)
    elif isinstance(node, list):
        for item in node:
            _authorization_subtrees(item, out)


def _params_used_in_authorization(template):
    subtrees = []
    _authorization_subtrees(template.get('Resources') or {}, subtrees)
    used = set()
    for subtree in subtrees:
        _referenced_params(subtree, used)
    return used & set(template.get('Parameters') or {})


class ParameterConstraintTest(unittest.TestCase):
    def test_every_authorization_parameter_rejects_wildcards(self):
        checked = 0
        for path in TEMPLATES:
            with open(path) as handle:
                template = yaml.load(handle, Loader=_Loader)
            params = template['Parameters']
            for name in sorted(_params_used_in_authorization(template)):
                spec = params[name]
                where = f'{os.path.basename(path)}:{name}'
                pattern = spec.get('AllowedPattern')
                allowed = spec.get('AllowedValues')

                self.assertTrue(
                    pattern or allowed,
                    f'{where} reaches an IAM authorization decision with no '
                    f'AllowedPattern or AllowedValues, so it can widen the '
                    f'policy it is interpolated into.')

                if allowed:
                    for value in allowed:
                        self.assertNotRegex(
                            str(value), r'[*?]',
                            f'{where} permits the wildcard value {value!r}.')

                if pattern:
                    # CloudFormation requires the whole value to match, so
                    # fullmatch is the faithful model.
                    compiled = re.compile(pattern)
                    for value in HOSTILE:
                        self.assertIsNone(
                            compiled.fullmatch(value),
                            f'{where} has AllowedPattern {pattern!r}, which '
                            f'accepts {value!r}. That value would widen every '
                            f'policy this parameter is interpolated into.')

                    # A pattern that rejects everything would pass the checks
                    # above while making the stack undeployable, so confirm the
                    # shipped value is still accepted.
                    default = spec.get('Default')
                    if default is not None:
                        self.assertIsNotNone(
                            compiled.fullmatch(str(default)),
                            f'{where} has AllowedPattern {pattern!r}, which '
                            f'rejects its own Default {default!r}.')
                checked += 1

        # If the walker ever stops finding parameters, this test would pass
        # while checking nothing.
        self.assertGreaterEqual(
            checked, 6,
            f'only {checked} authorization parameters found; the template walk '
            f'has probably broken, so this test is no longer checking anything.')


if __name__ == '__main__':
    unittest.main()
