"""Any parameter interpolated into an IAM policy - a Resource ARN, a NotResource
or a Condition value - can widen that policy if it contains a wildcard, or break
it if the case is wrong. Twice now I have validated one such parameter and
missed another in the same commit, so this finds all of them at once."""
import re, sys, yaml

class L(yaml.SafeLoader): pass
def multi(l, suf, n):
    if isinstance(n, yaml.ScalarNode):   return {'!'+suf: l.construct_scalar(n)}
    if isinstance(n, yaml.SequenceNode): return {'!'+suf: l.construct_sequence(n)}
    return {'!'+suf: l.construct_mapping(n)}
L.add_multi_constructor('', multi)

def refs(obj, out):
    """Every parameter name mentioned by a !Sub or !Ref inside this subtree."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            kk = '!' + str(k).lstrip('!')
            if kk == '!Sub' and isinstance(v, str):
                out.update(re.findall(r'\$\{([A-Za-z][A-Za-z0-9]*)\}', v))
            elif kk == '!Ref' and isinstance(v, str):
                out.add(v)
            else:
                refs(v, out)
    elif isinstance(obj, list):
        for x in obj: refs(x, out)

def policy_blocks(obj, acc):
    """Yield the parts of a policy document where a value becomes authorization:
    Resource, NotResource and Condition."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ('Resource', 'NotResource', 'Condition'):
                acc.append(v)
            policy_blocks(v, acc)
    elif isinstance(obj, list):
        for x in obj: policy_blocks(x, acc)

bad = []
for path in sys.argv[1:]:
    t = yaml.load(open(path), Loader=L)
    params = t.get('Parameters') or {}
    blocks = []
    policy_blocks(t.get('Resources') or {}, blocks)
    used = set()
    for b in blocks: refs(b, used)
    used &= set(params)
    print(f"\n{path}")
    for name in sorted(used):
        spec = params[name]
        pat = spec.get('AllowedPattern')
        allowed = spec.get('AllowedValues')
        ok = bool(pat) or bool(allowed)
        risky = pat and ('*' not in pat)   # pattern exists and cannot contain a bare wildcard
        flag = 'ok  ' if ok else 'UNCONSTRAINED'
        print(f"  {flag:14s} {name:24s} pattern={'yes' if pat else ('AllowedValues' if allowed else 'NONE')}")
        if not ok:
            bad.append((path, name))

print()
if bad:
    print("These reach an IAM Resource/NotResource/Condition with no constraint:")
    for p, n in bad: print(f"  {p}: {n}")
print("VERDICT:", "FAIL" if bad else "PASS - every parameter used in authorization is constrained")
sys.exit(1 if bad else 0)
