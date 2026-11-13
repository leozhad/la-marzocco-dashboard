"""Hold the Roles Anywhere deploy permissions and the device ceiling to shape.

Two findings drove these assertions, and both were real:

  rolesanywhere write on Resource '*'   let the deploy role repoint, disable or
                                        delete a trust anchor belonging to
                                        anything else in the account - a durable
                                        external way in, since a trust anchor
                                        accepts certificates from whatever CA it
                                        names
  execute-api Allow wildcarding the     raised the device ceiling to POST
  API id                                /api/device on EVERY API in the account,
                                        not just this project's, so the boundary
                                        contained nothing if the device role's
                                        own policy were ever widened

The service authorization reference splits the actions, and so does the policy:
CreateTrustAnchor and CreateProfile define no resource type (Resource must be
'*') but do support aws:RequestTag, while every other action takes a typed
resource and aws:ResourceTag. ListTagsForResource supports neither, so it is the
one action allowed unconditionally. These tests encode that split, because
getting it backwards fails in opposite directions: a condition an action does
not support denies a deploy, and a missing condition silently widens the grant.

The last test is the one that matters most over time. The tag condition on
create is a contract: the moment the trust anchor and profile are added to
main.yaml, they MUST carry ManagedBy=la-marzocco-dashboard or every deploy is
denied. That test fails loudly the moment a Roles Anywhere resource appears
without it, rather than letting a deploy discover it.
"""
import os
import re
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PIPELINE = os.path.join(REPO, 'cloudformation', 'pipeline.yaml')
MAIN = os.path.join(REPO, 'cloudformation', 'main.yaml')

OWNER_TAG = 'la-marzocco-dashboard'
# Actions that define no resource type in the service authorization reference,
# so a typed Resource would deny them outright.
RESOURCELESS = {'rolesanywhere:CreateTrustAnchor', 'rolesanywhere:CreateProfile'}
NO_CONDITION_SUPPORT = {'rolesanywhere:ListTagsForResource'}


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
    if not isinstance(node, dict):
        return None
    for key, value in node.items():
        if str(key).lstrip('!').lower() == tag.lower():
            return value
    return None


def _text(node):
    """Flatten a Resource entry to the string it will render to."""
    if isinstance(node, str):
        return node
    sub = _tagged(node, 'Sub')
    if isinstance(sub, str):
        return sub
    if isinstance(sub, list) and sub:
        return sub[0]
    return ''


def _load(path):
    with open(path) as handle:
        return yaml.load(handle, Loader=_Loader)


class DeviceIdentityPolicyTest(unittest.TestCase):
    def setUp(self):
        self.template = _load(PIPELINE)
        policy = (self.template['Resources']['DeployDeviceIdentityPolicy']
                  ['Properties']['PolicyDocument'])
        self.statements = policy['Statement']
        self.by_sid = {s.get('Sid'): s for s in self.statements}

    def _actions(self, sid):
        return set(_as_list(self.by_sid[sid].get('Action')))

    def test_creates_are_gated_on_writing_our_tag(self):
        """The only statement with Resource '*' may create, and only tagged."""
        create = self.by_sid['DeviceIdentityCreate']
        self.assertEqual(self._actions('DeviceIdentityCreate'), RESOURCELESS)
        self.assertEqual(create['Resource'], '*')
        self.assertEqual(
            create['Condition'],
            {'StringEquals': {'aws:RequestTag/ManagedBy': OWNER_TAG}},
        )

    def test_mutations_are_pinned_to_our_own_tagged_resources(self):
        manage = self.by_sid['DeviceIdentityManageOwnResources']
        self.assertEqual(
            manage['Condition'],
            {'StringEquals': {'aws:ResourceTag/ManagedBy': OWNER_TAG}},
        )
        resources = [_text(r) for r in _as_list(manage['Resource'])]
        self.assertEqual(len(resources), 2)
        for arn in resources:
            self.assertRegex(arn, r'^arn:aws:rolesanywhere:')
            self.assertRegex(arn, r':(trust-anchor|profile)/\*$')
            # The account and region come from the template, never a parameter,
            # so this cannot be aimed at another account.
            self.assertIn('${AWS::AccountId}', arn)
            self.assertIn('${AWS::Region}', arn)

    def test_no_create_action_hides_in_the_resource_scoped_statement(self):
        """A create in the typed statement would be denied at deploy time."""
        for sid in ('DeviceIdentityManageOwnResources', 'DeviceIdentityTag'):
            self.assertFalse(
                self._actions(sid) & RESOURCELESS,
                '%s holds an action that defines no resource type' % sid,
            )

    def test_only_the_action_without_condition_support_is_unconditional(self):
        """Every rolesanywhere Allow is conditioned, bar the one that cannot be."""
        for statement in self.statements:
            actions = set(_as_list(statement.get('Action')))
            rolesanywhere = {a for a in actions if a.startswith('rolesanywhere:')}
            if not rolesanywhere:
                continue
            if statement.get('Condition'):
                continue
            self.assertEqual(
                rolesanywhere, NO_CONDITION_SUPPORT,
                'unconditional rolesanywhere Allow: %s' % sorted(rolesanywhere),
            )

    def test_iam_reads_are_not_account_wide(self):
        """GetRole on '*' handed the pipeline every role in the account."""
        reads = self.by_sid['DeviceIdentityReads']
        resources = [_text(r) for r in _as_list(reads['Resource'])]
        self.assertTrue(resources)
        for arn in resources:
            self.assertNotEqual(arn, '*')
            self.assertRegex(arn, r'^arn:aws:iam::\$\{AWS::AccountId\}:(role|policy)/')

    def test_passrole_reaches_rolesanywhere_but_only_our_roles(self):
        """Creating a profile passes a role; only our prefixed roles may go."""
        statements = (self.template['Resources']['DeployIamPolicy']
                      ['Properties']['PolicyDocument']['Statement'])
        passrole = next(s for s in statements if s.get('Sid') == 'PassStackRoles')
        self.assertIn(
            'rolesanywhere.amazonaws.com',
            passrole['Condition']['StringEquals']['iam:PassedToService'],
        )
        self.assertRegex(
            _text(passrole['Resource']),
            r'role/la-marzocco-dashboard-\*$',
        )


class DeviceBoundaryApiPinTest(unittest.TestCase):
    def setUp(self):
        self.template = _load(PIPELINE)
        statements = (self.template['Resources']['DeviceRoleBoundary']
                      ['Properties']['PolicyDocument']['Statement'])
        self.by_sid = {s.get('Sid'): s for s in statements}

    def test_the_ceiling_names_one_api_and_one_route(self):
        allow = self.by_sid['InvokeDeviceRoute']
        arn = _text(allow['Resource'])
        self.assertIn('${LogApiId}', arn)
        self.assertTrue(
            arn.endswith('/POST/api/device'),
            'the ceiling must name the method and path, got %r' % arn,
        )
        # The API id segment must be the parameter, not a wildcard. Catching the
        # literal ':*/' is the regression: that is what the finding reported.
        self.assertNotIn(':*/', arn)

    def test_the_boundary_holds_exactly_one_allow(self):
        allows = [s for s in self.by_sid.values() if s.get('Effect') == 'Allow']
        self.assertEqual(len(allows), 1, 'a second Allow widens the device ceiling')

    def test_the_api_id_parameter_cannot_be_a_wildcard(self):
        param = self.template['Parameters']['LogApiId']
        pattern = param['AllowedPattern']
        for bad in ('*', '?', '', 'ab', 'ABCDE01234', 'abcde01234x', '*/*'):
            self.assertIsNone(
                re.match(pattern + r'\Z', bad),
                'AllowedPattern accepts %r, which would widen the ceiling' % bad,
            )
        for good in ('none', 'abcde01234', '0123456789'):
            self.assertIsNotNone(
                re.match(pattern + r'\Z', good), '%r should be accepted' % good)

    def test_the_default_cannot_match_a_real_api(self):
        """An un-supplied id must deny the device, never widen the ceiling."""
        default = self.template['Parameters']['LogApiId']['Default']
        self.assertEqual(default, 'none')
        # Real API ids are ten characters, so 'none' can never collide with one.
        self.assertNotEqual(len(default), 10)


class RolesAnywhereResourcesCarryTheTagTest(unittest.TestCase):
    """The create condition is a contract; this is the half that enforces it.

    main.yaml has no Roles Anywhere resources yet. When it gains them, they must
    be tagged ManagedBy=la-marzocco-dashboard or DeviceIdentityCreate denies the
    deploy. Asserting it here means that lands as a test failure rather than as a
    failed stack update.
    """

    def test_any_rolesanywhere_resource_is_tagged_as_ours(self):
        if not os.path.exists(MAIN):
            self.skipTest('main.yaml not present')
        template = _load(MAIN)
        found = []
        for name, resource in template.get('Resources', {}).items():
            if not str(resource.get('Type', '')).startswith('AWS::RolesAnywhere::'):
                continue
            found.append(name)
            tags = resource.get('Properties', {}).get('Tags')
            self.assertIsNotNone(
                tags, '%s has no Tags, so creating it will be denied' % name)
            values = {}
            for tag in _as_list(tags):
                if isinstance(tag, dict) and 'Key' in tag:
                    values[tag['Key']] = _text(tag.get('Value'))
            self.assertEqual(
                values.get('ManagedBy'), OWNER_TAG,
                '%s must carry ManagedBy=%s to satisfy DeviceIdentityCreate'
                % (name, OWNER_TAG),
            )
        # Deliberately not asserting that any were found: this branch adds the
        # permissions, not the resources.
        self.assertIsInstance(found, list)


if __name__ == '__main__':
    unittest.main()
