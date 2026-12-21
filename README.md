# La Marzocco Dashboard

A personal dashboard for a connected Linea Mini: machine status, recent espresso shots, and an interactive 3D model of the owner's white, stainless-steel, and walnut machine.

**[Open the dashboard](https://espresso.leozh.net/)** · [Machine snapshot](https://espresso.leozh.net/data.json) · [Release guide](docs/deployment.md) · [Changelog](CHANGELOG.md)

## What it does

- **The machine:** a photo-informed 3D model with white side panels, walnut controls, visible indicator lights, and a Connected Scale recessed into the drip tray. Orbit the model, switch camera views, or inspect its cutaway and exploded views.
- **Brew log:** lifetime shot and flush counters, seven-day activity in the machine's timezone, and up to five recent shots with duration, beverage yield, temperature target, and brew ratio.
- **Shot replay:** click the modeled paddle or press **Play selected shot**. Follow the extraction in the exterior or **Look inside** view, including the controller and ESP32 connectivity gateway. Playback supports pause, reset, and 1×/2×/4× speed.
- **Machine information:** boiler targets/readiness, power and cloud connection, scale connection/battery, brew-by-weight settings, standby settings, and firmware information when supplied by the cloud feed.
- **Grinder and dial-in:** grind history from a Mahlkönig E65S GbW, paired with the shots it produced, and a suggested grind setting with the reasoning and caveats behind it. Suggestions are always a setting the dial can reach: even thousandths of a millimetre (0.026, 0.028, 0.030). A move is as big as the evidence says: read between two settings the current coffee has already been pulled at when their shots straddle the target, otherwise along the grind response fitted within each coffee, and never more than one 0.006 mm test step past settings that have been measured. Coffee bags and dial-in targets are owner-editable, and a new bag can be filled in from a photo of its label, read by Claude Haiku 5.5, for the owner to check and save. See [Grinder integration](#grinder-integration).
- **Mobile and Matrix mode:** responsive layouts, opt-in touch interaction with the 3D model, and an optional persistent Matrix background. Reduced-motion preferences are respected.

The collector refreshes the snapshot **every five minutes**. An open browser checks for new JSON **every minute while visible**, preserves the selected shot and camera, and warns when readings are delayed. This is a read-only dashboard; its paddle and playback controls simulate a shot without operating the physical machine.

### This machine's setup

The owner-confirmed machine is **LM016332**, a classic Linea Mini with white panels and walnut/stainless controls.

| Component | Installed configuration |
| --- | --- |
| Scale tray | [Pantechnicon Linea Mini Drain Tray Kit](https://www.pantechnicondesign.com/products/linea-lunar-scale-mod?variant=17451672647), **Complete Kit (pre-2024), P361**. Square grille openings and a black insert; the weighing surface sits slightly above the tray. |
| Wood components | [Pantechnicon Linea Mini wood kit](https://www.pantechnicondesign.com/products/linea-mini-wood), for the classic (pre-2024) machine; the exact production years are the vendor's
description rather than anything this repository establishes. Walnut finish and stainless details follow the owner's photos. |
| Warming-deck cups | [Fellow Monty Demitasse](https://fellowproducts.com/products/monty-milk-art-cups), **3 oz / 90 ml**, matte white with copper bases. The model uses their handleless shape and rounded inner bowl. |
| Connected scale | The owner's La Marzocco Connected Scale. Pantechnicon markets the tray for Acaia Lunar; the tray name does not change the installed scale's identity or telemetry. |

The tray insert's published dimensions are 5.5 × 5 × 0.7 inches (139.7 × 127 × 17.78 mm). Other modeled accessory proportions are visual reconstructions. The kit listing offers different legs, portafilters, and badges; unconfirmed variants do not override the owner's photos. Accessory metadata lives in `web/machine-setup.mjs` and is distinct from cloud-reported readings.

### Understanding the readings

| Display | Meaning |
| --- | --- |
| Brew ratio | Dry coffee mass : beverage mass, normalized to 1:x. An 18g dose yielding 36g espresso is **1:2**. |
| Dry dose | Measured by the grinder and reported per grind. The typed **18g recipe default** in Brew log remains as a fallback for shots with no matching grind record, and is saved in that browser's localStorage. |
| Shot yield / `dose_value` | Recorded beverage output in grams. The cloud's brew-by-weight “dose” setting refers to output, not dry grounds. |
| Temperature | Brew-boiler or shot **target**, expressed in °F; not a continuous measured temperature trace. |
| Replay | Uses the recorded duration and final yield. Intermediate flow, cup fill, gauge needles, and internal motion are illustrative. |
| Scale | Connection, battery, and related settings when available. No live mass trace is received. The scale's **dose setting** (its Dose 1 / Dose 2 target weight) is read and used as the yield target; the dry dose comes from the grinder, not the scale. |

The classic Linea Mini paddle moves **right (OFF) → left (BREW)** around a central pivot; the broad walnut cover stays fixed. In brew-by-weight replay, flow stops at the recorded yield while the manual paddle stays left until returned. The model is a visual reconstruction, not service CAD or a wiring guide.

## Architecture

![Scheduled collection, browser delivery, and feed-watchdog alerting for the La Marzocco dashboard](generated-diagrams/application-architecture.png)

[Editable draw.io source](docs/application-architecture.drawio) · [Diagram previews and regeneration](docs/diagrams.md)

1. An EventBridge rule invokes the Python 3.12 Lambda collector every five minutes.
2. Lambda retrieves the La Marzocco login from Secrets Manager, reuses an installation key stored in S3, and reads the **first machine** returned by the cloud account.
3. The pinned `pylamarzocco==2.4.3` client collects dashboard, settings, schedule, and statistics. A small adapter preserves shot weights, temperature targets, and daily flush counts omitted by its typed statistics models.
4. Lambda renders the Jinja page shell and publishes a static frontend to S3. CloudFront serves it over HTTPS using an ACM certificate in `us-east-1`; Route 53 provides the domain alias. Collection and storage run in `us-west-2`.
5. The browser renders the vendored Three.js model, shot replay, and charts locally. `/data.json` is a generated snapshot, not a request-time machine API.
6. A second Lambda, the **feed watchdog** (`src/feed_watchdog.py`, function `la-marzocco-dashboard-feed-watchdog`), runs every 15 minutes from its own EventBridge rule, reads the published `/data.json` through CloudFront, keeps alert state in one SSM parameter, reads the collector's CloudWatch Logs log group to diagnose failures (with an optional Amazon Bedrock explanation), and e-mails the owner through SES when the snapshot is more than 30 minutes old and again when it resumes. It watches the published artifact, so it catches collector exceptions, a disabled schedule, publication faults, and stale CloudFront objects alike.

7. A separate ingestion path serves the grinder: a Raspberry Pi bridge signs requests with a device certificate and posts grind records to an HTTP API, whose Lambda writes them to DynamoDB. It shares only CloudFront and the browser with the path above. See [Grinder integration](#grinder-integration).

### Feed watchdog

The watchdog keeps one state record in SSM Parameter Store (`/la-marzocco-dashboard/feed-watchdog/state`) so a stall produces one "readings stopped" e-mail, a reminder every 24 hours while it lasts, and one "readings resumed" e-mail afterwards. Each alert inspects the collector log for the newest `Dashboard update failed` message and turns it into a cause and a fix:

| Collector error | Cause shown | Fix shown |
| --- | --- | --- |
| `USER_MUST_ACCEPT_POLICY` (returned as **HTTP 403**) | La Marzocco published new terms | Accept them in the La Marzocco Home app |
| HTTP 401 | Cloud login rejected | Update the Secrets Manager secret, clear the cached installation key |
| HTTP 429 / 5xx | Cloud outage, or a rate limit | Wait; the schedule retries every five minutes. If it persists for hours, lengthen the collection interval |

**A 403 from this API is far more likely to be the policy prompt than a rate limit, and the
collector's logs say so.** Every one of the 400 La Marzocco failures in the last fourteen
days was a 403 carrying `USER_MUST_ACCEPT_POLICY`, clustered entirely on two consecutive
days — a real outage that ended only when the terms were accepted in the app. There were
**no rate-limit responses at all** in that window, which is worth knowing before
diagnosing a 403 as load: check the response body before you throttle anything.
| `Task timed out`, `AccessDenied`, `No machines found` | Mapped individually | See `KNOWN_CAUSES` in `src/feed_watchdog.py` |
| No collector invocations | Schedule or Lambda disabled | Check the EventBridge rule |
| Fetch of `/data.json` fails | Site not answering | Check CloudFront and the bucket |
| Collector succeeded, snapshot still stale | Publication or CloudFront, not collection | Check the publisher's S3 writes and the `/data.json` cache behaviour |
| Anything else | Explained by Claude Haiku 5.5 on Bedrock (`WatchdogExplainModelId`, default `global.anthropic.claude-haiku-5-5`) from the error text, with the raw error included | |

The "collector succeeded" row is the one worth knowing: it fires when collection works and
publication does not, takes no Bedrock call, and reports the literal string `No error
logged` because there is no error to quote.

The explanation call is best-effort: if Bedrock fails, the e-mail falls back to the raw
error and the log has a `model explanation unavailable` warning. The watchdog's role may
invoke only the model named by `WatchdogExplainModelId`, through that global profile (the
same three-ARN grant the scan route uses); an empty value turns both the call and the
grant off. Haiku 5.5 rejects a `temperature` setting and returns a reasoning block before
its answer, so the call sets neither and reads the first text block, with `maxTokens`
1024 so the reasoning does not cut the answer off.

The e-mail is HTML plus plain text in the dashboard's own palette (`src/watchdog_email.py`). `aws lambda invoke --function-name la-marzocco-dashboard-feed-watchdog --payload '{"test":"stale"}'` sends a labelled sample without changing state; add `"simulate_error": "<text>"` to exercise the diagnosis for an arbitrary error. Sending requires the `AlertSenderDomain` to be a verified SES identity in the stack's region (see the release guide); SES sandbox accounts must also verify the recipient.

### Grinder integration

A Mahlkönig E65S GbW sits on its own WiFi access point and has no internet route. A
Raspberry Pi bridge (`gbw-bridge`, source in the companion `gbw-toolkit` repository)
polls it on one wireless interface and reaches AWS on another. The deployed systemd
unit passes `--interval 120`; the script's own default is 30 seconds, and the interval
doubles as the keep-alive that stops the grinder's access point sleeping, so changing it
is not purely a question of how fresh the data is.

The grinder's shot log is readable only because its SW300 firmware is patched; the
stock reader walks off the FRAM ring and reboots the grinder, so the bridge never
requests `/logs?*` unless `--logs-patched` says the patch is installed. Each log row
carries the grind setting in millimetres and the dose the grinder actually weighed,
which is what makes a dial-in suggestion possible at all.

![Certificate-authenticated Raspberry Pi bridge and token-authenticated browser writing to one DynamoDB table through two differently authorised API Gateway routes](generated-diagrams/grinder-architecture.png)

[Editable draw.io source](docs/grinder-architecture.drawio) · [Diagram previews and regeneration](docs/diagrams.md)

#### The 3D grinder, and what it does and does not claim

The grinder model has the same three modes as the machine — assembled, cutaway and
exploded — plus camera presets, zoom, auto-rotate and an "Interact with 3D" toggle
that hands the scroll wheel to the model only when asked, since the scene sits in a
sticky column beside a page that scrolls. Expand lifts it into a full-screen panel and
back without disturbing that column.

Two different standards of evidence are at work in it, and they should not be
conflated. The **exterior** follows Mahlkönig's own dimensioned drawing, brochure and
spec sheet, with every figure and its source recorded in `web/grinder-setup.mjs`; the
handful of numbers scaled off the drawing rather than published are marked there as
such. The **interior is illustrative**. Which parts exist, what Mahlkönig calls them,
their part numbers and the order they stack in all come from the spare-parts list's
exploded diagrams, but those diagrams carry no dimensions and no sectioned internal
view is published anywhere, so every internal height is an estimate chosen to keep the
documented stacking order inside the published exterior envelope. The cutaway says so
on screen, and `GRINDER.internals.placementIsEstimated` says so in the data. The burr
gap is drawn exaggerated — 0.058 mm at true scale is invisible — while the figure
beside it is the real logged one.

The hopper is drawn about three-quarters full, as the owner keeps it: a settled bed
with a flat top, deterministically seeded so it is identical on every load.

#### The device holds no long-lived credential

The bridge signs each request with a device certificate through **IAM Roles Anywhere**,
exchanging it for credentials that last 15 minutes.

The private key was generated on the Pi and the signing CA is held offline, away from it.
Both are **operational claims about physical custody, not properties anything here can
demonstrate** — no AWS-side artefact could ever show where a key was generated or where
a CA now lives. What *is* checkable: the key sits at `/etc/gbw-bridge/pki/device.key`,
mode `0640 root:gbw`, so it is not world-readable and the service reaches it by group;
and the trust anchor is a `CERTIFICATE_BUNDLE` holding a self-signed CA certificate
(`CN=la-marzocco-dashboard device CA`, `CA:TRUE, pathlen:0`) rather than an AWS Private
CA, so AWS never holds the signing key either. This replaced a
48-character bearer token in a file, which never expired, could not be told apart from a
copy of itself, and could only be revoked by rotating a secret and redeploying.

| Resource | Value |
| --- | --- |
| Trust anchor | `la-marzocco-dashboard-device-ca` — external CA, `CERTIFICATE_BUNDLE` source |
| Profile | `la-marzocco-dashboard-device` — 900-second sessions, the API's floor |
| Role | `la-marzocco-dashboard-device`, capped by `la-marzocco-deployment-pipeline-device-role-boundary` — spelled out because, unlike every other name in this table, it is **not** prefixed `la-marzocco-dashboard`. The boundary belongs to the pipeline stack, not this one: `pipeline.yaml` creates it as `${AWS::StackName}-device-role-boundary` and `main.yaml` accepts only that exact ARN via `AllowedPattern`. |
| Helper | `aws_signing_helper credential-process` on the Pi, run as a subprocess and its JSON parsed directly — deliberately *not* through an AWS SDK `credential_process` profile, so the bridge needs nothing beyond the standard library. There is no `~/.aws` on the Pi, and `ProtectHome=yes` in the unit means there could not be. |

The role's trust policy requires **two** independent facts: that the request arrived
through this trust anchor, and that the certificate's subject CN matches. Either alone is
a hole — without the anchor, any trust anchor anyone creates in the account could assume
the role; without the CN, every certificate the CA ever signs could.

That CN condition has a trap worth knowing before editing it, and it is AWS's own
documented behaviour rather than an inference: a mapping that omits the specifier drops
the tag, and [the attribute-mapping guide](https://docs.aws.amazon.com/rolesanywhere/latest/userguide/attribute-mapping-and-trust-policy.html)
says the condition "is disregarded when the principal tag is dropped due to attribute
mapping APIs". A `StringEquals` on the dropped key is therefore false — so a profile
whose mapping drops subject CN refuses the device while the trust policy and the anchor
both read as perfectly correct. The mapping is stated explicitly rather than inherited to
keep it out of reach of a future narrowing.

**Before adding a second certificate condition, widen the mapping first.** This
profile maps `x509Subject → CN` and nothing else. AWS's
[PKI best-practices guidance](https://aws.amazon.com/blogs/security/best-practices-for-integrating-iam-roles-anywhere-with-your-pki/)
recommends also conditioning on `aws:PrincipalTag/x509Issuer/CN` or
`aws:PrincipalTag/x509SAN/Name/CN`. Added to this trust policy as it stands, either would
silently evaluate false and lock the bridge out — the trap above, armed by the same narrow
mapping this section commends. The
inverse is worse and is why no condition here is written in deny form: a dropped tag
makes `StringNotEquals` evaluate *true*, turning a restriction into a grant.

#### Two routes, authorised differently

| Route | Authorisation | Reached via | Caller |
| --- | --- | --- | --- |
| `GET /api/log`, `POST /api/log` | `NONE` at the API; the Lambda requires **two** things in order — CloudFront's `x-origin-verify` secret header, then the owner token | CloudFront | The browser |
| `POST /api/scan` | Same as `/api/log`: origin secret, then the owner token, then the `scan` scope | CloudFront | The browser |
| `POST /api/device` | `AWS_IAM` | execute-api **directly** | The bridge |

The origin check runs *before* the token is looked at, and refuses if the secret is
unreadable rather than opening — `DisableExecuteApiEndpoint` is `false`, so this gate is
the only thing keeping the raw execute-api URL uncallable on the owner's routes. The
three outcomes, which can be reproduced read-only:

| Request | Result |
| --- | --- |
| direct to execute-api `/api/log` | `403 {"error":"forbidden"}` — the token is never examined |
| via `espresso.leozh.net/api/log` | `401 {"error":"unauthorised"}` — origin accepted, token rejected |
| via CloudFront with a viewer-supplied `x-origin-verify` | `401` — CloudFront's own value replaces the viewer's, so the header cannot be spoofed into the trusted path |

The device bypasses CloudFront deliberately, and it is worth naming the real reason
rather than the plausible one. The `/api/*` behaviour uses an origin request policy
(`la-marzocco-dashboard-log-api-origin`) that forwards exactly two headers,
`Authorization` and `Content-Type`. `x-amz-date` and `x-amz-content-sha256` are not
among them, so they never reach the origin and a SigV4 request through the distribution
fails for want of its date header.

`Host` is a *secondary* consideration, not the mechanism. SigV4 does sign `Host`, and a
distribution may well present the origin's domain rather than the viewer's — but whether
it does is configuration, not law. AWS ships `AllViewerExceptHostHeader` precisely so
API Gateway origins receive the origin's `Host`, which is the same substitution working
as intended elsewhere. An earlier draft of this README asserted the `Host` rewrite as
the cause; it was never tested, and an HTTP API answers every SigV4 failure with an
opaque `{"message":"Forbidden"}`, so the cause cannot be read off the behaviour anyway.

The browser cannot sign SigV4 without holding AWS credentials, so it keeps the token
path. Having two routes is the point — a stolen device certificate can post
readings and cannot touch bags or targets, and a leaked browser token cannot forge
grinds.

The handler recognises the device route by `requestContext.routeKey`, which API Gateway
writes after matching a route rather than taking from the caller, so arrival there is
proof the signature was already verified. The obvious objection — that some other
principal could invoke the function directly with a hand-crafted `routeKey` — is closed
by the function's resource policy, which admits only `apigateway.amazonaws.com` and
conditions that on `ArnLike` against the specific route ARNs, one permission per route. Authentication is not authorisation: the scope
check still applies, and a fully authenticated device may write only `grinds` and
`status`.

#### Scanning a bag label

The add-bag form has a **Scan the label** button, shown only once editing is unlocked.
On a phone it opens the camera. The page draws the photo onto a canvas at no more than
1568 px on the long side and re-encodes it as JPEG at quality 0.85, which also turns an
iPhone's HEIC into JPEG, then posts `{"image": "<base64 JPEG>"}` to `POST /api/scan`.

The Lambda (`scan_bag` in `src/log_api.py`) sends the image to Claude Haiku 5.5 through
the global cross-Region inference profile `global.anthropic.claude-haiku-5-5`
(stack parameter `BagScanModelId`) with a forced `record_bag` tool call: roaster, name,
roast date, origin, tasting notes and the fields it is unsure of. The prompt gives
today's date, says US labels write month/day, and says a best-by, use-by or packed date
is never the roast date. The name includes a product line printed apart from it (Black
Cat Sugar Glider Espresso, not Sugar Glider Espresso) and keeps a country that is part of
the printed name (Black Cat Ethiopia Ayla Bombe). Origin (countries, region, farm,
process) and tasting notes are separate fields, so neither ends up in the other.

The reading is treated as untrusted input. It is held to the same limits as a saved bag
(name 80, roaster 60, origin 120, tasting notes 200 characters, a real ISO date that is
not in the future),
and a value that fails is dropped and flagged rather than trimmed. The reply is a
**draft only**: the route writes nothing. The form is filled in, unsure fields are
outlined with a "Check ... before saving" note, and the owner edits and saves through
the ordinary `POST /api/log`. The photo is never stored or logged; the log line records
timing, token counts and which fields were read.

| Limit | Value | Why |
| --- | --- | --- |
| Decoded image | 2 MiB, JPEG only | Under Bedrock's 3.75 MB per image; a 1568 px photo is usually 0.3–0.8 MB |
| Request body | ~2.7 MiB (base64 of the image cap) | Well under API Gateway's 10 MB and Lambda's 6 MB synchronous payload |
| Bedrock read timeout | 15 s, no retry | Leaves room inside the function timeout |
| Function timeout | 20 s | API Gateway and CloudFront both stop waiting at 30 s, so the function answers first |
| Route throttle | 1 request/s, burst 2 | Every scan is a paid model call |

A reading takes 1.3 to 1.9 s and uses about 1,300 to 3,000 input and 200 output tokens,
roughly $0.0002 to $0.0004 a scan at the public list price of $0.10 per million input
and $0.50 per million output tokens. Failures map to replies the form shows while
staying usable: an undecodable photo is `422`, a busy model `503`, a timeout `504`, and
anything else `502`.

The function's role may invoke that one model and nothing else, granted three ways
because a global profile is authorised three times: the inference profile ARN in
`us-west-2`, the model ARN in `us-west-2`, and the region-less
`arn:aws:bedrock:::foundation-model/anthropic.claude-haiku-5-5`. Both model grants are
conditioned on `bedrock:InferenceProfileArn` naming the profile.

#### Dial-in targets

| Target | Source |
| --- | --- |
| Grams out | The scale's own Dose 1 / Dose 2 setting, whichever it reports active |
| Grams in | The grinder's measured dose |
| Brew ratio | **Derived** from those two whenever the scale is reporting; the owner-set ratio is the fallback used to infer a yield when the scale has never been seen |
| Shot time | A window the owner sets, 30–36 s by default |

The time target is a window because that is how dialling in works: anywhere inside it is
a good shot and there is nothing to correct. It is tested as a flow band rather than on
the clock, which is the correction that matters — a 30.8 g shot in 33 s sits dead centre
of the window and is five grams short, and a clock check would call it on target.

The scale sleeps on its own after a few minutes, and the machine then reports
`dose_mode: Continuous` while still reporting both dose values. The last reading is
therefore cached in the `machine` partition and reused, and the page says whether it is
showing a live or a remembered figure. That is sound rather than a convenience: the dose
setting is configuration the owner changes deliberately on the scale, not a measurement
that goes stale.

#### Pairing a shot with its grind

`observed_utc` on a grind is when the **bridge first saw it**, not when it happened, and
the bridge polls every two minutes as deployed. A shot pulled straight after grinding can finish
before the poll that notices the grind, so the grind is stamped *after* the shot it
produced. Pairing therefore tolerates bounded skew in both directions, takes the nearest
grind rather than the latest, and lets each grind be claimed only once. Requiring the
grind to be strictly earlier looks like causality but is really an assumption about
polling, and it silently dropped shots.

A shot with no paired grind is excluded from the advice rather than guessed at, and the
advice is scoped to the current coffee bag, so `shots_used` is often small and the
caveats say so.

### Publication and caching

The collector's Lambda package includes `web/` beside `lambda_function.py`, and only that
one does: `log-api-package` gets `src/log_api.py` alone, and the seven helper functions in
`main.yaml` are inline `ZipFile` bodies. The publisher hashes static file paths and contents and uploads assets to `assets/<hash>/`. It writes an asset completion marker only after that bundle is uploaded, then publishes **JSON followed by HTML**. Older bundles remain available for previously cached pages.

Static assets carry a one-year immutable browser cache header. HTML and JSON use `no-cache, must-revalidate`; CloudFront also applies the limits configured in its cache behaviors. Content comparison excludes refresh timestamps. Meaningful changes invalidate `/` and `/index.html`, `/data.json`, or both as appropriate.

Collection failures preserve the last published snapshot. Asset upload failures occur before JSON/HTML publication. The two snapshot objects are written sequentially, so publication is not a multi-object atomic transaction.

### Data and access boundaries

The site and `data.json` are publicly readable and have no viewer sign-in. The snapshot includes machine identifiers and settings; inspect the published schema before adapting this project for another machine. La Marzocco login credentials are retrieved server-side from Secrets Manager. The S3 origin blocks direct public access and permits CloudFront through Origin Access Control.

S3 also holds publisher state under `.cache/`, including the La Marzocco installation
key. That prefix **is** an access-control boundary, and the mechanism is worth stating
precisely because it is one explicit statement rather than a structural separation: the
bucket policy allows the distribution `s3:GetObject` across the bucket, and a second
statement (`DenyCloudFrontPublisherState`) denies it on `.cache/*`. Fetching
`/.cache/installation_key.json` through the site returns 403.

That `Deny` is the whole protection. It must survive any future edit to the bucket
policy, and an `Allow`-only reading of that policy will look complete while removing it
would publish the installation key. An earlier version of this README claimed the
opposite — that the prefix was a naming convention and not a boundary — which is the
most dangerous shape of documentation error available: a wrong negative, which nothing
fails to reveal.

Recent shots and daily aggregates come from the machine cloud, which exposes only the latest five shots. A DynamoDB table (`la-marzocco-dashboard-log`) therefore keeps the history the cloud forgets, plus grinder records, coffee bags, and dial-in targets. Matrix preferences and the fallback dose remain local to each browser.

That table is partitioned by writer rather than by convenience, so IAM can confine each one with `dynamodb:LeadingKeys`:

| Partition key | Holds | Written by |
| --- | --- | --- |
| `espresso` | Coffee bags and dial-in targets | The write API, for the **owner** only |
| `espresso` | Grind records and the bridge's status heartbeat | The write API, for the **bridge** only |
| `shots` | Shot history beyond the cloud's five | The collector |
| `machine` | Machine state the collector observes — currently the scale's dose setting | The collector |

The two callers of the write API have **disjoint** scopes, and that is the control
rather than a detail of it: `SCOPES = {OWNER: {"bags", "targets", "scan"}, BRIDGE: {"grinds",
"status"}}`. `scan` is a capability, not a collection: it is checked on `POST /api/scan`
and writes nothing. The owner's token cannot write a grind record, and the device cannot touch
bags or targets or reach the label reader, so neither credential can forge the other's data even though both write
to the same partition. A request reaching outside its scope is refused with 403 and
logged, because the interesting case is the bridge trying to write targets — that means
its credential was taken.

The collector may `PutItem` only on `shots` and `machine`; writes to `espresso` are
denied, so a compromised collector cannot overwrite the owner's bags or targets.
Widening that condition is the tempting fix for an unrelated permissions error and
should be resisted; the partition is the thing to change.

Its **reads** are not partition-scoped, and that is deliberate rather than an oversight:
the collector reads bags, targets and grinds from `espresso` on every run to compute the
advice. So the confinement is one-directional. Only the log API's role is scoped in both
directions, conditioning `GetItem` and `PutItem` alike on `LeadingKeys: [espresso]`.

## Develop locally

Use **Python 3.12** and **Node.js 20 or later**. Node is needed for the JavaScript unit tests; there is no npm install or frontend bundler. Three.js 0.170.0 and its companion modules are vendored under `web/vendor/`.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt

curl -fsS https://espresso.leozh.net/data.json -o /tmp/espresso-data.json
python tools/preview.py --data /tmp/espresso-data.json
python -m http.server 8769 --bind 127.0.0.1 --directory build/preview
```

Open **http://127.0.0.1:8769/**. The preview tool uses the production renderer with an existing snapshot and makes no AWS or machine API calls. The `curl` command above only downloads the public snapshot; substitute your own JSON file if desired. Regenerate the preview after edits, then reload the page.

### Checks

```bash
python -m unittest discover -s tests -p '*_test.py' -v
node --test tests/*_test.mjs
```

Expect **265 tests** from the Python suite. A lower count means `requirements-dev.txt`
was skipped: five modules import `yaml` to parse the CloudFormation templates, and
`unittest` reports their absence as five import errors beside a passing count, so a
missing `pyyaml` reads as "241 passed" when 24 tests never ran — and those 24 are
precisely the ones the security sections above rest on. Check the count, not the word OK.
(`pytest` is louder here: it reports the same thing as collection *errors* and aborts
rather than carrying on, so it cannot be misread the same way.)

The Python suite mocks cloud access. It covers statistics parsing, timezone grouping,
rendering, publication order and failure handling, and — the parts the security sections
above rest on — the write API's scopes and field validation (`log_api_test.py`), the
label reader's authorisation, input caps and model-output limits against a fake Bedrock
client (`bag_scan_test.py`), the
device route's authorisation (`device_route_test.py`), the Roles Anywhere grants and the
tag conditions that confine them (`device_identity_policy_test.py`), the permissions
boundary's Lambda-origin exemption (`boundary_lambda_origin_test.py`), template parameter
constraints (`parameter_constraint_test.py`), the build artifact contract
(`artifact_contract_test.py`), and the pipeline's S3 template staging
(`pipeline_deploy_test.py`). Shot/grind pairing and the dial-in suggestion are in
`advisor_test.py` and `grinder_feed_test.py`.

Node covers ratios, replay timing and paddle states, plus the bag lifecycle,
attribution, photo scaling and how a scan fills the form (`grinder_test.mjs`) and the target window, derived yield and target
provenance (`target_window_test.mjs`, `target_yield_test.mjs`, `target_note_test.mjs`). CodeBuild runs both suites before packaging.

For visual changes, check desktop and mobile layouts, tab switching, paddle/playback interactions, cutaway/exploded views, and Matrix/reduced-motion behavior. In the browser console, `window.espressoDiagnostics()` reports data freshness, selected shot, model/replay state, and Matrix state.

### Where to make changes

| Path | Responsibility |
| --- | --- |
| `src/lambda_function.py` | Cloud collection, statistics adapter, rendering, S3 publication, invalidation |
| `src/feed_watchdog.py`, `src/watchdog_email.py` | Snapshot freshness checks, alert state, error diagnosis, and the alert e-mail |
| `src/log_api.py` | The write API: scopes, token and SigV4 route handling, field validation, DynamoDB writes, and the bag-label reader (`scan_bag`) |
| `src/grinder_feed.py` | Assembling the published grinder section, scale dose reading and its cache |
| `src/advisor.py` | Pairing shots with grinds, fitting grinder sensitivity, and the dial-in suggestion |
| `web/grinder.mjs` | Grinder tab: advice, grind history, bags, label scanning, targets, owner unlock |
| `scripts/owner-token.sh` | Fetches the owner token to the clipboard or the login keychain |
| `web/index.html` | Jinja page shell and embedded initial snapshot |
| `web/dashboard.js`, `web/dashboard.css` | Tabs, telemetry, brew log, refresh behavior, responsive layout |
| `web/machine.js`, `web/machine-setup.mjs` | Procedural 3D model, owner-confirmed accessories, materials, cameras, cutaway/exploded views |
| `web/paddle-kinematics.mjs`, `web/shot-replay.mjs` | Paddle movement and illustrative extraction playback |
| `web/espresso-ratio.mjs`, `web/matrix.js` | Recipe ratios and optional background animation |
| `web/vendor/` | Three.js modules and upstream license |
| `tools/preview.py` | Local staging of the production frontend |
| `tests/` | Python and Node regression suites |
| `buildspec.yml` | Linux build, tests, and Lambda packaging |
| `cloudformation/main.yaml`, `cloudformation/pipeline.yaml` | Application and CodePipeline infrastructure |
| `docs/`, `generated-diagrams/` | Release guide, editable architecture diagrams, and PNG previews |
| `tools/generate_architecture_diagrams.py` | Reproducible diagram XML generation |

`deploy-pipeline.sh` is current and load-bearing — see [Deployment](#deployment); it is
the one script the pipeline cannot run for you, and `cloudformation/main.yaml`'s device
boundary depends on the API id it resolves at deploy time. The *other* root deployment
shell scripts, `src/lambda_function_optimized.py`, `cloudformation/cache-optimization.yaml`, and root `lambda_*test*.json` captures belong to earlier workflows. They are retained for reference; use the current buildspec, preview tool, and release guide. The original `.kiro/specs/` documents are historical design records.

## Deployment

### Primary: AWS CodePipeline

The primary deployment workflow is **GitHub → AWS CodePipeline → CodeBuild → CloudFormation → Lambda code update**. The pipeline watches the GitHub repository's `main` branch through CodeConnections.

![GitHub-triggered CodePipeline deployment of infrastructure and application code](generated-diagrams/github-pipeline-architecture.png)

[Editable draw.io source](docs/github-pipeline-architecture.drawio) · [Release and rollback procedure](docs/deployment.md)

1. **Source:** push the tested, reviewed commit to GitHub `main`; CodePipeline retrieves it through the configured connection.
2. **Build:** CodeBuild runs the Python and Node suites and packages the collector, dependencies, and `web/` using `buildspec.yml`.
3. **Deploy:** CloudFormation creates and executes the application change set, then a helper Lambda updates the collector's code.
4. **Verify:** check the pipeline execution and the public dashboard after the next scheduled collection, or invoke the collector for an immediate refresh.

Infrastructure changes belong in the CloudFormation templates and are applied through this workflow. Changing a local `.env` file does not update the deployed configuration.

`deploy-pipeline.sh` deploys the **pipeline** stack itself, which the pipeline cannot deploy for you. It stages `cloudformation/pipeline.yaml` in S3 under a hash of its contents and deploys by `--template-url`, because that template passed CloudFormation's 51,200-byte limit for an inline template body — a limit whose error names the request rather than the file, so it reads as a malformed call. On a clean account the stack's own artifacts bucket does not exist yet; set `TEMPLATE_BUCKET` to one you already own for the first deploy.

### Alternative: private GitLab and manual AWS release

The private path uses **GitLab → committed source archive → CodeBuild → direct Lambda code update**. An operator starts the build and deployment separately; a GitLab push alone does not trigger AWS. This alternative updates application code only and does not apply CloudFormation changes.

See the [private release diagram](generated-diagrams/cicd-pipeline-architecture.png), [editable source](docs/cicd-pipeline-architecture.drawio), and [manual release procedure](docs/deployment.md#alternative-private-gitlab-and-aws).

### Deployment reference

Configuration checked **2026-11-14** against the live account; these identifiers describe this installation, not defaults for a new deployment.

| Resource | Value |
| --- | --- |
| Public site | `https://espresso.leozh.net/` |
| AWS region | `us-west-2` |
| Application stack | `la-marzocco-dashboard` |
| Collector Lambda | `la-marzocco-dashboard-updater` — Python 3.12, 512 MB, 300s timeout |
| Schedule | `la-marzocco-dashboard-schedule` — `rate(5 minutes)` |
| Website bucket | `la-marzocco-dashboard-exwneqtv` |
| CloudFront distribution | `E1CKKDNSRS9CLJ` |
| Build project | `la-marzocco-deployment-pipeline-build` |
| CodePipeline | `la-marzocco-deployment-pipeline-pipeline` |
| Log API Lambda | `la-marzocco-dashboard-log-api` — Python 3.12, 256 MB |
| Write API | `AWS::ApiGatewayV2` HTTP API, `$default` stage, 5 req/s with a burst of 10 |
| Log table | `la-marzocco-dashboard-log` — partitions `espresso`, `shots`, `machine` |
| Device identity | Roles Anywhere trust anchor `…-device-ca`, profile `…-device` (900 s) |
| Secrets | `…-lamarzocco-credentials` (the cloud login the collector reads), `…-log-token` (owner), `…-origin-verify` (CloudFront). There is no bridge token. Two unreferenced secrets, `la-marzocco-github-token` and `la-marzocco-pipeline-credentials`, still exist in the account from earlier workflows and are deletion candidates. |

The collector requires `S3_BUCKET_NAME` and `LAMARZOCCO_SECRET_NAME`; `CLOUDFRONT_DISTRIBUTION_ID` enables invalidation. `LOG_TABLE_NAME` opens the log table, which backs two independent things — shot history is persisted whether or not the grinder feature is on, so that it starts accumulating before a bridge exists — and `GRINDER_FEATURE_ENABLED` switches the published grinder section on. With the flag off, nothing grinder-related is added to the published snapshot at all — an absent key is how the page knows the feature is off. The secret contains `username` and `password`. Previewing and unit testing do not require these settings.

For a new installation, adapt the CloudFormation templates and parameters, provide a registered cloud-connected machine and Secrets Manager credentials, and package the collector using the buildspec. Domain provisioning expects an existing Route 53 hosted zone and creates a CloudFront certificate in `us-east-1`. The legacy shell scripts are not a maintained one-command bootstrap.

## Operations

These examples use the owner's `leo` CLI profile and explicitly select `us-west-2`. Use the credentials for the intended account and confirm identity before making changes; the profile's default region may differ.

```bash
aws --profile leo --region us-west-2 sts get-caller-identity
aws --profile leo --region us-west-2 logs tail \
  /aws/lambda/la-marzocco-dashboard-updater --since 1h
aws --profile leo --region us-west-2 codepipeline get-pipeline-state \
  --name la-marzocco-deployment-pipeline-pipeline
aws --profile leo --region us-west-2 codebuild list-builds-for-project \
  --project-name la-marzocco-deployment-pipeline-build --sort-order DESCENDING
```

| Symptom | Check |
| --- | --- |
| Old readings, but page loads | The watchdog e-mail names the cause. Otherwise inspect `data.json`'s `timestamp`, the enabled EventBridge rule, and collector logs. A collection error leaves old data available. |
| No watchdog e-mail during a stall | Check `/aws/lambda/la-marzocco-dashboard-feed-watchdog` logs, the SES identity for the sender domain, and the SSM state parameter. |
| Missing or broken 3D model | Confirm the Lambda ZIP includes `web/`, the referenced `assets/<hash>/` files exist, and the browser console has no module-load errors. |
| Cloud authentication fails | Check Secrets Manager configuration and cloud-account machine registration. The collector persists its installation key in S3. |
| Wrong ratio | While the scale is reporting, the ratio is derived: grams out come from its dose setting and grams in from the grinder, so check both devices first. Edit the ratio only if no scale reading has ever been recorded — then it is the fallback the yield is inferred from, and the only thing there is to fix. The typed Brew log dose applies only to shots with no matching grind record. |
| Dial-in advice looks stuck | Check `shots_used` in `data.json`. A shot with no paired grind is excluded, and the advice is scoped to the current bag, so it can legitimately rest on one or two samples. |
| GitLab push did not deploy | Start the private release procedure; there is no GitLab-triggered AWS pipeline. |
| Failed CodePipeline deployment | Inspect CodePipeline stage status, CodeBuild logs, and application CloudFormation events. |

To refresh immediately, invoke the collector and inspect its returned `statusCode`. **This publishes to the live website**; it is not a read-only test.

```bash
aws --profile leo --region us-west-2 lambda invoke \
  --function-name la-marzocco-dashboard-updater \
  --payload '{}' /tmp/espresso-refresh.json
cat /tmp/espresso-refresh.json
```

Operating cost depends on traffic, collection duration, build frequency, storage, and invalidation volume. The repository does not establish a measured monthly total or a fixed percentage saving; use actual AWS billing data for those figures.

## References

- [pylamarzocco](https://github.com/zweckj/pylamarzocco) — cloud client.
- [Linea Mini parts catalog](https://lamarzoccousa.com/wp-content/uploads/2019/04/Lineamini_Parts_Catalog_V1.5COLOR.pdf) and [classic Linea Mini manual](https://home.lamarzoccousa.com/wp-content/uploads/2023/09/Linea-Mini-Manual.pdf) — mechanical layout and paddle operation.
- [Connected Scale](https://home.lamarzoccousa.com/product/connected-scale/), [brew-by-weight](https://home.lamarzoccousa.com/using-brew-by-weight-with-the-linea-mini/), and [brew ratios](https://home.lamarzoccousa.com/using-espresso-brew-ratios/) — scale and recipe semantics.
- [Connected-machine retrofit guide](https://home.lamarzoccousa.com/installation-guide-linea-mini-connected-machine-retrofit-kit/) — gateway/controller context. PCB placement in the visualization is illustrative.
- [AWS architecture diagram skill](https://github.com/awslabs/agent-plugins/tree/main/plugins/deploy-on-aws/skills/aws-architecture-diagram) — official AWS4 icon styling and draw.io workflow used for the diagrams.

## License

[MIT](LICENSE). Vendored Three.js code retains its [upstream MIT license](web/vendor/THREE-LICENSE.txt).
