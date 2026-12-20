#!/usr/bin/env python3
"""Generate editable architecture diagrams; export previews with draw.io desktop.

Layout follows awslabs/agent-plugins' aws-architecture-diagram skill.
Uses only the Python standard library. See docs/diagrams.md for validation/export.
"""

from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
FONT = "fontFamily=Helvetica;"
INK = "light-dark(#232F3E,#F5F5F5)"
COLORS = {
    "compute": ("#FFF2E8", "#ED7100"),
    "network": ("#EDE7F6", "#8C4FFF"),
    "storage": ("#E8F5E9", "#3F8624"),
    "integration": ("#FCE4EC", "#E7157B"),
    "security": ("#FFEBEE", "#DD344C"),
    "developer": ("#EDE7F6", "#8C4FFF"),
    "management": ("#FCE4EC", "#E7157B"),
    "ai": ("#E0F2F1", "#01A88D"),
    "business": ("#FFEBEE", "#DD344C"),
    "general": ("#F5F5F5", "#666666"),
}


class Diagram:
    def __init__(self, name, title, subtitle, height=1100):
        self.name = name
        self.height = height
        self.file = ET.Element("mxfile", host="Electron", version="29.6.1")
        diagram = ET.SubElement(self.file, "diagram", name=title, id=name)
        model = ET.SubElement(
            diagram, "mxGraphModel", dx="2040", dy=str(height), grid="0",
            gridSize="10", guides="1", tooltips="1", connect="1", arrows="1",
            fold="1", page="0", pageScale="1", pageWidth="2040",
            pageHeight=str(height), math="0", shadow="0",
        )
        self.root = ET.SubElement(model, "root")
        self.containers = set()
        ET.SubElement(self.root, "mxCell", id="0")
        ET.SubElement(self.root, "mxCell", id="1", parent="0")
        self.text("title", title, 30, 25, 1280, 42, size=30, bold=True)
        self.text("subtitle", subtitle, 30, 70, 1280, 30, size=16)
        self.box("separator", "", 30, 105, 1280, 2,
                 "shape=line;strokeWidth=2;strokeColor=#FF9900;")
        self.box("aws-cloud", "AWS Cloud", 250, 140, 1060, height - 180,
                 "shape=mxgraph.aws4.group;grIcon=mxgraph.aws4.group_aws_cloud;"
                 "container=1;pointerEvents=0;collapsible=0;verticalAlign=top;"
                 "align=left;spacingLeft=30;fontSize=14;fontStyle=1;"
                 "fillColor=light-dark(#232F3E0D,#232F3E0D);fillStyle=auto;"
                 f"strokeColor=#232F3E;fontColor={INK};")
        self.box("legend-bg", "", 1350, 30, 650, height - 50,
                 "rounded=1;arcSize=3;fillColor=light-dark(#EDF3FF,#305363);"
                 "fillStyle=auto;strokeColor=#AABBD4;")
        self.text("legend-title", "How it works", 1380, 55, 580, 35, size=22, bold=True)

    def box(self, key, value, x, y, w, h, style, parent="1"):
        cell = ET.SubElement(self.root, "mxCell", id=key, value=value,
                             style=FONT + "html=1;" + style, vertex="1", parent=parent)
        ET.SubElement(cell, "mxGeometry", x=str(x), y=str(y), width=str(w),
                      height=str(h), attrib={"as": "geometry"})
        return cell

    def text(self, key, value, x, y, w, h=40, size=14, bold=False):
        return self.box(key, value, x, y, w, h,
                        "text;whiteSpace=wrap;strokeColor=none;fillColor=none;"
                        f"fontColor={INK};align=left;verticalAlign=top;"
                        f"fontSize={size};fontStyle={int(bold)};")

    def region(self, key, label, x, y, w, h):
        self.box(key, label, x, y, w, h,
                 "shape=mxgraph.aws4.group;grIcon=mxgraph.aws4.group_region;"
                 "container=0;pointerEvents=0;collapsible=0;"
                 "fillColor=light-dark(#0C7B7D0D,#0C7B7D0D);fillStyle=auto;"
                 "strokeColor=#00A4A6;fontColor=#00A4A6;dashed=1;"
                 "fontSize=14;fontStyle=1;align=left;verticalAlign=top;spacingLeft=30;")

    def service(self, key, category, label, sub, shape, color, x, y):
        tint, stroke = COLORS[color]
        self.containers.add(key)
        self.box("container-" + key, category, x, y, 120, 120,
                 f"fillColor=light-dark({tint},#29333F);fillStyle=auto;"
                 f"strokeColor={stroke};fontColor={stroke};"
                 "rounded=1;arcSize=10;whiteSpace=wrap;verticalAlign=top;fontStyle=1;"
                 "fontSize=12;container=1;pointerEvents=0;collapsible=0;strokeWidth=1.5;")
        self.box(key, f"{label}<div><i>{sub}</i></div>", 36, 30, 48, 48,
                 "sketch=0;outlineConnect=0;shape=mxgraph.aws4.resourceIcon;"
                 f"resIcon=mxgraph.aws4.{shape};fillColor={stroke};strokeColor=#FFFFFF;"
                 f"fontColor={INK};fontSize=11;fontStyle=0;"
                 "verticalLabelPosition=bottom;verticalAlign=top;align=center;"
                 "labelWidth=116;whiteSpace=wrap;aspect=fixed;",
                 parent="container-" + key)

    def actor(self, key, label, shape, x, y):
        """A box for something outside AWS, with an icon in it.

        ONLY USE ICON NAMES VERIFIED TO RENDER. The AWS4 reference lists an
        `iot_*` set of "thing" icons - iot_coffee_pot, iot_generic,
        iot_hardware_board and so on - and NONE of them exists in this draw.io
        build. Named through `resIcon` they draw a filled grey rectangle;
        named directly as a `shape` they draw an empty outlined one. The
        grinder and the Pi rendered as blank squares twice, once each way,
        while the browser beside them looked correct.

        Verified present by rendering a probe sheet and looking at it:

            users, user              people
            internet, internet_alt1/2  cloud
            generic                  a microchip - good for a single-board
                                     computer
            gear                     a cog - good for a burr grinder
            generic_application, generic_database, generic_firewall,
            disk, tape_storage, traditional_server, corporate_data_center,
            iot_core, iot_device_management, iot_events, iot_analytics,
            iot_sitewise

        Verified ABSENT: every iot_* "thing" icon, iot_greengrass,
        on_premise_server. If you need a new icon, probe it before shipping it,
        because a missing one fails silently as a plain square rather than
        erroring.
        """
        self.box(key, label, x, y, 140, 120,
                 "rounded=1;whiteSpace=wrap;verticalAlign=top;spacingTop=8;"
                 "fontStyle=1;fontSize=12;container=1;pointerEvents=0;collapsible=0;"
                 "fillColor=light-dark(#F5F5F5,#29333F);fillStyle=auto;"
                 f"strokeColor=light-dark(#666666,#D4D4D4);fontColor={INK};")
        self.box(key + "-icon", "", 46, 48, 48, 48,
                 "shape=mxgraph.aws4.resourceIcon;"
                 f"resIcon=mxgraph.aws4.{shape};fillColor=#545B64;strokeColor=#FFFFFF;",
                 parent=key)

    def edge(self, key, source, target, label="", ports=(1, .5, 0, .5),
             points=(), label_pos=0, label_dx=0, label_dy=-12):
        """Connect service containers (not icons) so lines stop at box borders.

        The label sits at ``label_pos`` along the path (-1 source .. 1 target),
        shifted by an absolute ``(label_dx, label_dy)`` offset in pixels.
        """
        source = "container-" + source if source in self.containers else source
        target = "container-" + target if target in self.containers else target
        ex, ey, ix, iy = ports
        cell = ET.SubElement(
            self.root, "mxCell", id=key, edge="1", parent="1", source=source, target=target,
            style=FONT + "edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;"
            "endArrow=block;endFill=1;strokeWidth=1.5;"
            "strokeColor=light-dark(#545B64,#D4D4D4);"
            f"exitX={ex};exitY={ey};entryX={ix};entryY={iy};",
        )
        geom = ET.SubElement(cell, "mxGeometry", relative="1", attrib={"as": "geometry"})
        if points:
            arr = ET.SubElement(geom, "Array", attrib={"as": "points"})
            for x, y in points:
                ET.SubElement(arr, "mxPoint", x=str(x), y=str(y))
        if label:
            child = ET.SubElement(
                self.root, "mxCell", id=key + "-label", value=label,
                style=FONT + "edgeLabel;html=1;align=center;verticalAlign=middle;"
                f"fontColor={INK};fontSize=12;labelBackgroundColor=none;",
                vertex="1", connectable="0", parent=key,
            )
            lg = ET.SubElement(child, "mxGeometry", relative="1", x=str(label_pos),
                               y="0", attrib={"as": "geometry"})
            ET.SubElement(lg, "mxPoint", x=str(label_dx), y=str(label_dy),
                          attrib={"as": "offset"})

    def step(self, n, title, description, x, y, legend_y):
        style = ("rounded=1;fillColor=#007CBD;strokeColor=default;"
                 "strokeWidth=2;shadow=1;glass=0;fontColor=#FFFFFF;"
                 "fontStyle=1;align=center;verticalAlign=middle;")
        self.box(f"step-{n}", str(n), x, y, 28, 28, style + "fontSize=16;")
        self.box(f"legend-badge-{n}", str(n), 1380, legend_y, 40, 38,
                 style + "fontSize=22;")
        self.text(f"legend-copy-{n}",
                  f"<b>{title}</b><div><span style=\"color: light-dark(rgb(0,0,0), "
                  f"rgb(255,255,255));\">{description}</span></div>",
                  1432, legend_y, 538, 90)

    def save(self):
        path = ROOT / "docs" / (self.name + ".drawio")
        path.parent.mkdir(exist_ok=True)
        ET.indent(self.file)
        ET.ElementTree(self.file).write(path, encoding="unicode")
        print(path.relative_to(ROOT))


def application():
    d = Diagram("application-architecture", "La Marzocco dashboard",
                "Scheduled cloud snapshots · static delivery · interactive 3D in the browser · feed watchdog", 1630)
    d.region("region-west", "us-west-2 · collection, storage, and feed watchdog", 280, 580, 1000, 990)
    d.actor("browser", "Web browser", "users", 30, 380)
    d.actor("lm-cloud", "La Marzocco<br>Cloud API", "internet", 30, 860)
    d.text("browser-note", "Three.js model + shot replay<br>Matrix preference and the<br>"
           "fallback dry dose stay in<br>browser localStorage; a<br>"
           "paired grind overrides it.", 30, 530, 190, 115)
    d.text("machine-note", "Linea Mini + ESP32 gateway<br>and Connected Scale<br><br>"
           "Machine telemetry reaches<br>La Marzocco's cloud. The<br>"
           "grinder does not: it has its<br>own path, in the grinder<br>"
           "diagram.", 30, 700, 190, 160)
    d.service("dns", "DNS", "Amazon Route 53", "Domain alias", "route_53", "network", 320, 180)
    d.service("cert", "TLS certificate", "ACM", "us-east-1", "certificate_manager_3", "security", 920, 180)
    d.service("cdn", "Delivery", "Amazon CloudFront", "HTTPS + OAC", "cloudfront", "network", 620, 380)
    d.service("schedule", "Schedule", "Amazon EventBridge", "Every 5 minutes", "eventbridge", "integration", 320, 640)
    d.service("collector", "Compute", "AWS Lambda", "Collect + render", "lambda", "compute", 620, 640)
    d.service("site", "Storage", "Amazon S3", "Site + state", "s3", "storage", 920, 640)
    d.service("secret", "Credentials", "Secrets Manager", "Cloud login", "secrets_manager", "security", 620, 880)
    d.service("logtable", "Records", "Amazon DynamoDB", "Grinds, bags, targets", "dynamodb", "storage", 320, 880)
    d.edge("schedule-collect", "schedule", "collector", "invoke")
    d.edge("collect-table", "collector", "logtable", "read grinds, bags,<br>targets, past shots",
           (0, .5, 1, .5), [(530, 700), (530, 940)], label_pos=.25, label_dx=0, label_dy=-20)
    d.edge("collect-secret", "collector", "secret", "read credentials", (.5, 1, .5, 0),
           label_dx=58, label_dy=0)
    d.edge("collect-api", "collector", "lm-cloud", "HTTPS reads", (0, .85, 1, .5),
           [(580, 742), (580, 920)], label_pos=.8, label_dy=-14)
    d.edge("collect-site", "collector", "site", "assets → JSON → HTML")
    d.edge("dns-browser", "dns", "browser", "DNS lookup / alias", (0, .5, .5, 0),
           [(100, 240)], label_pos=-.2)
    d.edge("cert-cdn", "cert", "cdn", "TLS certificate", (.5, 1, .5, 0),
           [(980, 340), (680, 340)])
    d.edge("browser-cdn", "browser", "cdn", "HTTPS · JSON poll every 60s")
    d.edge("cdn-site", "cdn", "site", "S3 origin reads · OAC", (.85, 1, .5, 0),
           [(722, 540), (980, 540)], label_pos=.1)
    d.edge("collect-invalidate", "collector", "cdn", "invalidate<br>changed paths", (.5, 0, .5, 1),
           label_dx=-50, label_dy=-10)
    d.text("state-note", "S3 state: installation key, content hashes, asset completion markers.<br>"
           "Site objects: index.html, data.json, assets/&lt;hash&gt;/*.<br>"
           "Collection errors leave the last published snapshot available.",
           790, 880, 400, 110)
    d.text("table-note", "The collector only reads this table. Everything that<br>"
           "writes to it - the Pi bridge and the owner's browser - is<br>"
           "in the grinder diagram, with the identity each one uses.",
           290, 1012, 420, 60, size=12)
    d.actor("owner", "Owner<br>e-mail inbox", "user", 30, 1340)
    d.service("watch-schedule", "Schedule", "Amazon EventBridge", "Every 15 minutes", "eventbridge", "integration", 320, 1100)
    d.service("watchdog", "Monitoring", "AWS Lambda", "Feed watchdog", "lambda", "compute", 620, 1100)
    d.service("logs", "Diagnosis", "CloudWatch Logs", "Collector log group", "cloudwatch_2", "management", 920, 1100)
    d.service("ses", "Alerts", "Amazon SES", "Owner e-mail", "simple_email_service", "business", 320, 1340)
    d.service("bedrock", "Optional AI", "Amazon Bedrock", "Claude Haiku", "bedrock", "ai", 620, 1340)
    d.service("state", "Alert state", "SSM Parameter Store", "One parameter", "systems_manager", "management", 920, 1340)
    d.edge("watch-invoke", "watch-schedule", "watchdog", "invoke")
    d.edge("watch-feed", "watchdog", "cdn", "GET /data.json<br>via CloudFront", (.85, 0, 1, .5),
           [(722, 1060), (1240, 1060), (1240, 440)], label_pos=.1, label_dx=-52, label_dy=0)
    d.edge("watch-logs", "watchdog", "logs", "collector errors")
    d.edge("watch-bedrock", "watchdog", "bedrock", "explain<br>unknown error", (.5, 1, .5, 0),
           label_pos=.2, label_dx=-50, label_dy=0)
    d.edge("watch-state", "watchdog", "state", "read / write state", (.85, 1, .5, 0),
           [(722, 1260), (980, 1260)], label_pos=.05)
    d.edge("watch-ses", "watchdog", "ses", "send alert", (.15, 1, .5, 0),
           [(638, 1260), (380, 1260)], label_pos=.05)
    d.edge("ses-owner", "ses", "owner", "alert e-mail", (0, .5, 1, .5), label_pos=.45)
    d.text("watch-note", "Alerts after 30 minutes without a fresh snapshot,<br>"
           "reminds every 24 hours, and reports recovery.", 790, 1490, 440, 50)
    steps = [
        ("Collect on a schedule", "EventBridge invokes the Python 3.12 collector every five minutes.", 516, 712),
        ("Authenticate the collector", "Lambda reads the cloud login from Secrets Manager and reuses the installation key stored in S3.", 640, 806),
        ("Read the machine snapshot", "pylamarzocco queries La Marzocco's cloud. This collector never connects directly to the machine or the scale. The grinder is the exception and reaches the account by its own route.", 566, 862),
        ("Publish a complete frontend", "Upload hashed assets first, then data.json, then index.html. Reuse existing asset bundles on later refreshes.", 816, 712),
        ("Resolve the public domain", "Route 53 points espresso.leozh.net to CloudFront. DNS is separate from the HTTP request path.", 196, 252),
        ("Provide HTTPS", "CloudFront uses an ACM certificate issued in us-east-1. The collection workload runs in us-west-2.", 816, 350),
        ("Read and explore", "CloudFront serves the S3 content. The browser polls JSON every minute while visible; replay and 3D controls run locally.", 381, 452),
        ("Refresh changed content", "Lambda invalidates /, /index.html and /data.json as needed. Timestamp-only changes do not trigger invalidations.", 692, 596),
        ("Run the feed watchdog", "A second EventBridge rule invokes the la-marzocco-dashboard-feed-watchdog Lambda every 15 minutes.", 516, 1172),
        ("Check the published feed", "The watchdog fetches /data.json through CloudFront, the same path a browser uses, and checks the snapshot age.", 1174, 730),
        ("Diagnose a stall", "It reads the newest collector failure from CloudWatch Logs. Unrecognized errors can be explained by Amazon Bedrock (Claude Haiku).", 816, 1172),
        ("Track alert state", "One SSM Parameter Store parameter records whether the feed is stalled and when the last e-mail went out.", 836, 1272),
        ("E-mail the owner", "Amazon SES sends the stopped, daily reminder, and resumed messages with the cause and the fix.", 196, 1412),
    ]
    for n, (title, desc, x, y) in enumerate(steps, 1):
        d.step(n, title, desc, x, y, 115 + (n - 1) * 118)
    d.save()


def grinder():
    d = Diagram("grinder-architecture", "Grinder records and the write API",
                "Certificate-authenticated bridge \u00b7 two routes authorised differently \u00b7 "
                "dial-in advice from paired records", 1560)
    d.region("region-west", "us-west-2 \u00b7 write API, records, and dial-in advice",
             280, 420, 1000, 1080)

    # gear, not an iot_ "thing" icon: those do not exist in this draw.io build
    # and render as blank squares. A cog is also the better likeness - the
    # grinder's whole job is a pair of geared burrs.
    d.actor("grinder", "Mahlk&#246;nig<br>E65S GbW", "gear", 30, 180)
    # generic renders as a microchip, which is as close to a single-board
    # computer as this icon set gets.
    d.actor("bridge", "Raspberry Pi<br>bridge", "generic", 30, 560)
    d.actor("browser", "Owner's<br>browser", "users", 30, 1000)
    d.text("grinder-note", "Patched firmware records the<br>burr gap with every dose.<br>"
           "Stock firmware logs the dose<br>but not the setting.",
           30, 312, 210, 100, size=12)
    d.text("bridge-note", "Holds an X.509 key and no<br>long-lived credential. The key<br>"
           "was generated on the Pi; the<br>signing CA is kept offline.",
           30, 692, 210, 100, size=12)
    d.text("browser-note", "Cannot sign SigV4 without AWS<br>credentials, so it keeps a<br>"
           "bearer token in localStorage<br>and goes through CloudFront.",
           30, 1132, 210, 100, size=12)

    d.service("anchor", "Device identity", "IAM Roles Anywhere", "Trust anchor + profile",
              "identity_access_management_iam_roles_anywhere", "security", 320, 180)
    d.service("sts", "Credentials", "AWS STS", "15-minute session", "sts", "security", 620, 180)
    d.service("devrole", "Authorisation", "IAM role", "One route only",
              "identity_and_access_management", "security", 920, 180)
    d.service("token", "Owner token", "Secrets Manager", "Checked in the function",
              "secrets_manager", "security", 320, 480)
    d.service("apigw", "Write API", "API Gateway HTTP", "POST /api/device", "api_gateway",
              "network", 620, 480)
    d.service("alarms", "Monitoring", "CloudWatch alarms", "Write failures", "cloudwatch_2",
              "management", 920, 480)
    d.service("sns", "Alerts", "Amazon SNS", "Owner topic", "sns", "integration", 920, 700)
    d.service("logfn", "Validation", "AWS Lambda", "Scope + field checks", "lambda",
              "compute", 620, 760)
    d.service("cdn", "Delivery", "Amazon CloudFront", "/api/log behaviour", "cloudfront",
              "network", 320, 1040)
    d.service("table", "Records", "Amazon DynamoDB", "One table, four prefixes", "dynamodb",
              "storage", 620, 1040)
    d.service("site", "Published", "Amazon S3", "data.json snapshot", "s3", "storage", 620, 1300)
    d.service("collector", "Advice", "AWS Lambda", "Collector + advisor", "lambda",
              "compute", 920, 1300)
    d.service("bedrock", "Label reader", "Amazon Bedrock", "Claude Haiku 5.5", "bedrock",
              "ai", 920, 860)

    d.edge("grinder-bridge", "grinder", "bridge", "read /logs,<br>then reset",
           (.5, 1, .5, 0), label_dx=66, label_dy=-30)
    d.edge("bridge-anchor", "bridge", "anchor", "CreateSession",
           (1, .2, 0, .5), [(220, 584), (220, 240)], label_pos=.42, label_dx=58, label_dy=0)
    d.edge("anchor-sts", "anchor", "sts", "mapped attributes")
    d.edge("sts-role", "sts", "devrole", "session for role")
    d.edge("bridge-apigw", "bridge", "apigw", "SigV4 POST, straight to execute-api",
           (1, .5, 0, .5), [(500, 620), (500, 540)], label_pos=.1, label_dy=-14)
    d.edge("browser-cdn", "browser", "cdn", "bearer token",
           (1, .5, 0, .5), [(245, 1060), (245, 1100)], label_pos=.4, label_dy=-14)
    d.edge("cdn-apigw", "cdn", "apigw", "/api/log \u00b7 origin secret",
           (1, .5, 0, .6), [(520, 1100), (520, 552)], label_pos=-.55, label_dy=-14)
    d.edge("apigw-logfn", "apigw", "logfn", "AWS_IAM verified<br>before the function runs",
           (.5, 1, .5, 0), label_dx=78, label_dy=0)
    d.edge("logfn-token", "logfn", "token", "read owner token",
           (0, .5, 1, .5), [(560, 820), (560, 540)], label_pos=.3, label_dy=-14)
    d.edge("logfn-alarms", "logfn", "alarms", "errors and 5xx",
           (1, .5, 0, .5), [(840, 820), (840, 540)], label_pos=.3, label_dy=-14)
    d.edge("alarms-sns", "alarms", "sns", "in alarm", (.5, 1, .5, 0), label_dx=-42, label_dy=0)
    d.edge("logfn-table", "logfn", "table", "write within scope",
           (.5, 1, .5, 0), label_dx=70, label_dy=0)
    d.edge("table-collector", "table", "collector", "read for publication",
           (1, .5, .5, 0), [(980, 1100)], label_pos=-.35, label_dy=-14)
    d.edge("collector-site", "collector", "site", "advice in data.json", (0, .5, 1, .5))
    # Below the logfn-alarms leg (y 820) and clear of the cdn-apigw riser (x 520).
    d.edge("logfn-bedrock", "logfn", "bedrock", "read a label", (1, .9, 0, .0667))

    d.text("scope-note", "<b>Disjoint scopes, not ranked ones.</b> The bridge may write "
           "<i>grinds</i> and <i>status</i>; the owner<br>may write <i>bags</i> and "
           "<i>targets</i> and <i>scan</i> a label. Neither set contains the other, so a stolen certificate<br>"
           "cannot change a target and a leaked token cannot forge a grind. The function<br>"
           "tells them apart by requestContext.routeKey, which API Gateway writes after<br>"
           "matching a route rather than taking it from the caller.",
           300, 1186, 560, 104, size=12)

    steps = [
        ("Weigh and record the dose",
         "The grinder's own load cell weighs every dose. Patched firmware logs it together with the burr gap in millimetres, which stock firmware does not record.",
         176, 200),
        ("Read once and clear",
         "The bridge polls /logs every two minutes and resets the buffer, so each record is read exactly once. A reset that returns an empty body is a success, not a parse error.",
         86, 424),
        ("Exchange a certificate for credentials",
         "The Pi presents its client certificate to IAM Roles Anywhere, which validates it against the trust anchor's CA and asks STS for a session.",
         236, 396),
        ("Map the certificate to a role",
         "The profile maps the certificate's subject CN to a session tag, and the role's trust policy requires that tag. A certificate from the same CA with another CN therefore gets nothing. The condition is written in positive form on purpose: on a dropped tag a StringNotEquals would evaluate true and turn the restriction into a grant.",
         966, 316),
        ("Sign the request, and skip CloudFront",
         "The bridge signs SigV4 with the 15-minute credentials and posts straight to execute-api, because the /api/* origin request policy forwards only Authorization and Content-Type - so x-amz-date and x-amz-content-sha256 never reach the origin and the signature cannot be reconstructed there.",
         406, 626),
        ("Check the scope, not the caller's word",
         "The function derives the caller from the matched route, then refuses any key outside that caller's scope. Authentication is not authorisation.",
         686, 722),
        ("Store the record",
         "One table holds grinds, bags, targets and shot history under separate key prefixes, so the IAM policy can grant each writer only its own.",
         666, 950),
        ("Pair a grind with its shot",
         "The collector pairs each shot with the nearest grind inside a bounded window, allowing skew in both directions because a grind can be observed after the shot it produced.",
         966, 1182),
        ("Publish the advice",
         "The advisor compares measured flow against the target window and writes the suggested burr gap into data.json. The dashboard renders that; it never computes it.",
         786, 1268),
        ("Alert on write failures",
         "Alarms on the function's errors and the API's 5xx responses notify the owner's SNS topic, so a bridge that quietly stops being able to write gets noticed.",
         966, 636),
        ("Read a bag label into a draft",
         "The owner's photo goes through CloudFront to POST /api/scan, past the same origin secret and token. Claude Haiku 5.5 reads it; the reply is held to the saved-bag limits and only fills the form. Nothing is written and the photo is not kept.",
         766, 882),
    ]
    for n, (title, desc, x, y) in enumerate(steps, 1):
        d.step(n, title, desc, x, y, 115 + (n - 1) * 128)
    d.save()


def release():
    d = Diagram("cicd-pipeline-architecture", "Private-source release workflow",
                "Alternative manual releases · private GitLab source · AWS CodeBuild packaging", 980)
    d.region("region-west", "us-west-2", 280, 210, 1000, 680)
    d.actor("gitlab", "Private GitLab<br>repository", "internet", 30, 260)
    d.actor("operator", "Release operator<br>local Git + AWS CLI", "generic_application", 30, 640)
    d.service("source", "Build input", "Amazon S3", "Committed archive", "s3", "storage", 340, 300)
    d.service("build", "Build + test", "AWS CodeBuild", "buildspec.yml", "codebuild", "developer", 640, 300)
    d.service("artifact", "Build output", "Amazon S3", "Lambda ZIP", "s3", "storage", 940, 300)
    d.service("target", "Application", "AWS Lambda", "Dashboard updater", "lambda", "compute", 640, 676)
    d.edge("gitlab-operator", "gitlab", "operator", "same committed<br>revision", (.5, 1, .5, 0),
           label_pos=-.3, label_dx=52, label_dy=0)
    d.edge("operator-source", "operator", "source", "git archive<br>→ S3", (1, .2, 0, .5),
           [(215, 664), (215, 360)], label_pos=-.3, label_dx=-40, label_dy=0)
    d.edge("source-build", "source", "build", "S3 source override")
    d.edge("build-artifact", "build", "artifact", "tests pass → ZIP")
    d.edge("artifact-operator", "artifact", "operator", "download + verify", (.5, 1, 1, .4),
           [(1000, 520), (235, 520), (235, 688)], label_pos=-.15)
    d.edge("operator-target", "operator", "target", "UpdateFunctionCode + invoke", (1, .8, 0, .5))
    d.text("artifact-note", "Input and output use separate keys<br>in the existing private artifact bucket.",
           890, 570, 340, 65)
    d.text("publish-note", "After code update: invoke the collector,<br>then verify the public dashboard.<br>"
           "See the application architecture for publishing.", 850, 720, 385, 100)
    d.text("no-trigger-note", "GitLab stores source.<br>A push alone does not<br>start an AWS deployment.",
           30, 805, 190, 80)
    steps = [
        ("Record the source revision", "Commit and push to the private gitlab remote. Archive that exact committed revision; exclude local untracked files.", 62, 420),
        ("Stage the build input", "Upload source.zip under manual-deployments/&lt;commit&gt;/ in the existing private S3 artifact bucket.", 294, 372),
        ("Start the managed build", "An operator starts CodeBuild with per-build S3 source/artifact overrides. The saved project remains CodePipeline-backed.", 536, 372),
        ("Test and package", "CodeBuild runs Python and Node tests and packages the Python module, dependencies and web/ in lambda-deployment-package.zip.", 836, 372),
        ("Check the release artifact", "Download the output and compare the packaged application files with the committed source. Retain the prior Lambda ZIP for rollback.", 1012, 456),
        ("Update and verify", "Use the Lambda revision ID to guard the code update, invoke the collector, and verify its response plus the public HTML and JSON.", 391, 748),
    ]
    for n, (title, desc, x, y) in enumerate(steps, 1):
        d.step(n, title, desc, x, y, 120 + (n - 1) * 125)
    d.text("legend-scope", "<b>Application code releases only</b><br>"
           "This path does not execute a CloudFormation change set.<br>"
           "The primary CodePipeline workflow is documented separately.",
           1380, 875, 580, 80)
    d.save()


def github_pipeline():
    d = Diagram("github-pipeline-architecture", "Primary CodePipeline deployment",
                "GitHub source · tested builds · CloudFormation changes · Lambda code delivery", 1070)
    d.region("region-west", "us-west-2 · CodePipeline orchestration", 280, 210, 1000, 800)
    d.actor("github", "GitHub repository<br>main branch", "internet", 30, 300)
    d.service("pipeline", "Orchestration", "AWS CodePipeline", "Source → build", "codepipeline", "developer", 340, 300)
    d.service("build", "Build + test", "AWS CodeBuild", "buildspec.yml", "codebuild", "developer", 640, 300)
    d.service("artifacts", "Artifacts", "Amazon S3", "Source + build", "s3", "storage", 940, 300)
    d.service("stack", "Infrastructure", "AWS CloudFormation", "App change set", "cloudformation", "management", 940, 680)
    d.service("updater", "Code delivery", "AWS Lambda", "Pipeline updater", "lambda", "compute", 640, 680)
    d.service("target", "Application", "AWS Lambda", "Dashboard updater", "lambda", "compute", 340, 680)
    d.service("watchdog", "Application", "AWS Lambda", "Feed watchdog", "lambda", "compute", 340, 860)
    d.edge("github-pipeline", "github", "pipeline", "Code-<br>Connections", label_pos=-.5, label_dx=-6, label_dy=-20)
    d.edge("pipeline-build", "pipeline", "build", "Build stage")
    d.edge("build-artifacts", "build", "artifacts", "BuildOutput")
    d.edge("artifacts-stack", "artifacts", "stack", "template +<br>parameters", (.5, 1, .5, 0),
           label_pos=-.2, label_dx=44, label_dy=0)
    d.edge("stack-updater", "stack", "updater", "Deploy · run order 3", (0, .5, 1, .5))
    d.edge("artifacts-updater", "artifacts", "updater", "read packaged ZIP", (.2, 1, .5, 0),
           [(964, 550), (700, 550)], label_pos=.05)
    d.edge("updater-target", "updater", "target", "UpdateFunctionCode", (0, .5, 1, .5))
    d.edge("updater-watchdog", "updater", "watchdog", "UpdateFunctionCode · same ZIP", (.5, 1, 1, .5),
           [(700, 920)], label_pos=.4)
    d.text("pipeline-scope", "Arrows show pipeline stage order and artifact flow.<br>"
           "CodePipeline starts the CloudFormation and updater actions.", 760, 880, 480, 60)
    d.text("github-note", "This configuration watches<br>GitHub, not GitLab.<br>"
           "Private manual releases use<br>the alternative workflow.", 30, 485, 190, 100)
    steps = [
        ("Fetch GitHub source", "The configured source action watches leozhad/la-marzocco-dashboard:main through a CodeStarSourceConnection action.", 196, 372),
        ("Build the source artifact", "CodePipeline starts the same CodeBuild project used by private releases. This path uses its default CODEPIPELINE source.", 536, 372),
        ("Store build artifacts", "The default buildspec exports the build tree, including cloudformation/main.yaml and the Lambda deployment ZIP.", 836, 372),
        ("Apply infrastructure changes", "Deploy run orders 1 and 2 create and execute the application CloudFormation change set.", 1012, 600),
        ("Deliver application code", "After the change set completes, the UpdateLambdaFunction action invokes the helper Lambda at run order 3. It extracts the ZIP from BuildOutput.", 836, 752),
        ("Update both functions", "The helper updates the dashboard updater and the feed watchdog from the same package; each handler selects its module. EventBridge keeps both schedules running.", 536, 752),
    ]
    for n, (title, desc, x, y) in enumerate(steps, 1):
        d.step(n, title, desc, x, y, 120 + (n - 1) * 125)
    d.text("legend-scope", "<b>Primary automated deployment workflow</b><br>"
           "A private GitLab push does not trigger this pipeline.<br>"
           "No GitHub personal access token is used by its source action.",
           1380, 900, 580, 80)
    d.save()


if __name__ == "__main__":
    application()
    grinder()
    release()
    github_pipeline()
