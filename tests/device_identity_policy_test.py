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

    def test_tagging_cannot_be_used_to_acquire_ownership(self):
        """The escalation this policy had: tag a foreign resource, then mutate it.

        Gating TagResource on aws:RequestTag alone let the role write the very
        tag the mutating statement trusts, so it could adopt another workload's
        trust anchor and then update or delete it. The resource-side condition
        is what makes ownership only confirmable, never acquirable.
        """
        tag = self.by_sid['DeviceIdentityTag']
        equals = tag['Condition']['StringEquals']
        self.assertEqual(equals.get('aws:ResourceTag/ManagedBy'), OWNER_TAG,
                         'TagResource must require the resource to be ours already')
        self.assertEqual(equals.get('aws:RequestTag/ManagedBy'), OWNER_TAG,
                         'TagResource must still only write our own tag value')

    def test_every_tag_write_is_gated_on_existing_ownership(self):
        """Any action that can set a tag must check the resource side too.

        Stated over all statements rather than one Sid, so adding another
        tag-writing action in a new statement cannot reopen the same hole.
        """
        writers = {'rolesanywhere:TagResource', 'rolesanywhere:UntagResource'}
        for statement in self.statements:
            actions = set(_as_list(statement.get('Action')))
            if not actions & writers:
                continue
            equals = (statement.get('Condition') or {}).get('StringEquals') or {}
            self.assertEqual(
                equals.get('aws:ResourceTag/ManagedBy'), OWNER_TAG,
                '%s may write tags without proving the resource is ours'
                % statement.get('Sid'),
            )

    def test_rolesanywhere_is_passed_one_named_role_not_the_prefix(self):
        """A profile makes its role assumable from outside; the prefix is too wide.

        The other services receive a role attached to compute this template
        defines, so a prefix is fine for them. Roles Anywhere is different: any
        future la-marzocco-dashboard-* role would become eligible to be exposed
        outside the account the day it was added.
        """
        statements = (self.template['Resources']['DeployIamPolicy']
                      ['Properties']['PolicyDocument']['Statement'])
        by_sid = {s.get('Sid'): s for s in statements}

        general = by_sid['PassStackRoles']
        services = _as_list(general['Condition']['StringEquals']['iam:PassedToService'])
        self.assertNotIn('rolesanywhere.amazonaws.com', services,
                         'the prefixed PassRole must not reach Roles Anywhere')

        device = by_sid['PassDeviceRoleToRolesAnywhere']
        self.assertEqual(
            _as_list(device['Condition']['StringEquals']['iam:PassedToService']),
            ['rolesanywhere.amazonaws.com'],
        )
        arn = _text(device['Resource'])
        self.assertTrue(arn.endswith(':role/la-marzocco-dashboard-device'),
                        'the device role must be named in full, got %r' % arn)
        self.assertNotIn('*', arn)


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

    def test_another_api_stays_unreachable_even_if_the_allow_is_widened(self):
        """The route does not exist yet, so the Allow will be tempting to widen.

        A NotResource Deny pinned to this API means the worst case of wildcarding
        the Allow is losing the route restriction, not reaching every API in the
        account.
        """
        deny = self.by_sid['NeverAnotherApi']
        self.assertEqual(deny['Effect'], 'Deny')
        self.assertEqual(_as_list(deny['Action']), ['execute-api:*'])
        self.assertNotIn('Resource', deny,
                         'a Resource alongside NotResource would not deny other APIs')
        arn = _text(deny['NotResource'])
        self.assertIn('${LogApiId}', arn)
        self.assertIn('${AWS::AccountId}', arn)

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


class NoStaleSecretGrantsTest(unittest.TestCase):
    """The deploy role must not be able to read a GitHub token.

    The pipeline authenticates to GitHub with a CodeStar connection. It used to
    use a personal access token, and the grant to read that token outlived the
    token's use by about fourteen months - the secret's last access was long
    before the connection replaced it.

    That grant was the short end of a long escalation: a PAT with repository
    write access, readable by the role that deploys this account, means anyone
    who can make this role read a secret can push to the repository this
    pipeline deploys from, and the pipeline deploys whatever it finds there.
    """

    def test_no_policy_grants_read_on_a_github_token_secret(self):
        template = _load(PIPELINE)
        for name, resource in template.get('Resources', {}).items():
            if resource.get('Type') != 'AWS::IAM::ManagedPolicy':
                continue
            document = resource['Properties']['PolicyDocument']
            for statement in document['Statement']:
                if statement.get('Effect') != 'Allow':
                    continue
                actions = [a.lower() for a in _as_list(statement.get('Action'))]
                if not any('secretsmanager' in a for a in actions):
                    continue
                for entry in _as_list(statement.get('Resource')):
                    self.assertNotIn(
                        'github-token', _text(entry),
                        '%s/%s grants read on a GitHub token secret'
                        % (name, statement.get('Sid')))

    def test_the_source_action_uses_a_connection_not_a_token(self):
        """If this ever changes back, the grant above becomes necessary again -
        and the test above would then be wrong rather than the template."""
        with open(PIPELINE) as handle:
            body = handle.read()
        self.assertIn('CodeStarSourceConnection', body)
        self.assertNotIn('OAuthToken', body)
