#!/usr/bin/env python3
"""Generate the typed OCPP messages and the validation tables.

    python3 tools/gen.py [schemas-src]       (default: schemas-src/, see fetch_schemas.sh)

Reads the OCPP-J JSON schemas of 1.6, 2.0.1 and 2.1 and writes:

  gen/v16.am, gen/v201.am, gen/v21.am
      one class per message (V201BootNotificationRequest ...) and per
      object type (V201ChargingStationType ...): typed getters / setters
      over the JSON payload (JsonValue).
  runtime/Amalgame_Ev_Ocpp_Schemas.h
      the schemas reduced to what the validator checks (types, required,
      enums, string lengths, bounds, array sizes, unknown properties),
      as one compact JSON text per version.
  docs/messages.md
      the actions of each version.
  amalgame.toml
      the class list between the GENERATED markers.

Deterministic: same schemas, same output (sorted, no timestamps).
Standard library only.
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSIONS = [("v16", "V16", "1.6"), ("v201", "V201", "2.0.1"), ("v21", "V21", "2.1")]


def pascal(name):
    s = re.sub(r"[^0-9A-Za-z]", "_", name)
    parts = [p for p in s.split("_") if p]
    out = "".join(p[0].upper() + p[1:] for p in parts)
    if not out or out[0].isdigit():
        out = "X" + out
    return out


def first_sentence(text, limit=110):
    if not text:
        return ""
    t = " ".join(text.replace("\r", " ").replace("\n", " ").split())
    m = re.match(r"(.+?[.])(\s|$)", t)
    if m:
        t = m.group(1)
    if len(t) > limit:
        t = t[: limit - 3].rstrip() + "..."
    return t


def load_version(src, vdir):
    """{message name: schema} with message name = <Action>Request / <Action>Response."""
    msgs = {}
    d = os.path.join(src, vdir)
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".json"):
            continue
        with open(os.path.join(d, fn), encoding="utf-8") as f:
            s = json.load(f)
        base = fn[:-5]
        if vdir == "v16":
            name = base if base.endswith("Response") else base + "Request"
        elif base.endswith("Request") or base.endswith("Response"):
            name = base
        else:
            name = base + "Request"            # 2.1 NotifyPeriodicEventStream (SEND only)
        msgs[name] = s
    return msgs


class Ctx:
    def __init__(self, prefix):
        self.prefix = prefix
        self.defs = {}         # def name -> schema (deduplicated over files)
        self.classes = {}      # class name -> (schema, description, action or None, kind)
        self.order = []

    def ref_name(self, ref):
        assert ref.startswith("#/definitions/"), ref
        return ref[len("#/definitions/"):]


def resolve(ctx, node):
    while "$ref" in node:
        node = ctx.defs[ctx.ref_name(node["$ref"])]
    return node


def node_kind(ctx, node):
    n = resolve(ctx, node)
    t = n.get("type")
    if t == "object":
        return "object"
    if t == "array":
        return "array"
    if t == "string":
        return "string"
    if t == "integer":
        return "int"
    if t == "number":
        return "float"
    if t == "boolean":
        return "bool"
    if t is None and "properties" not in n and "items" not in n:
        return "any"
    raise ValueError("unsupported schema node: %r" % (n,))


# ── compact validation schema ────────────────────────────────────────

def compact(ctx, node):
    if "$ref" in node:
        return {"r": ctx.ref_name(node["$ref"])}
    t = node.get("type")
    out = {}
    if t == "object":
        out["t"] = "o"
        props = node.get("properties", {})
        out["p"] = {k: compact(ctx, props[k]) for k in sorted(props)}
        req = node.get("required", [])
        if req:
            out["q"] = sorted(req)
        if node.get("additionalProperties") is False:
            out["x"] = 1
    elif t == "array":
        out["t"] = "a"
        if "items" in node:
            out["i"] = compact(ctx, node["items"])
        if "minItems" in node:
            out["mi"] = node["minItems"]
        if "maxItems" in node:
            out["ma"] = node["maxItems"]
    elif t == "string":
        out["t"] = "s"
        if "maxLength" in node:
            out["ml"] = node["maxLength"]
        if "minLength" in node:
            out["nl"] = node["minLength"]
        if "enum" in node:
            out["e"] = list(node["enum"])
        if node.get("format") == "date-time":
            out["f"] = "dt"
    elif t in ("integer", "number"):
        out["t"] = "i" if t == "integer" else "n"
        if "minimum" in node:
            out["mn"] = node["minimum"]
        if "maximum" in node:
            out["mx"] = node["maximum"]
        if "multipleOf" in node:
            out["mo"] = node["multipleOf"]
    elif t == "boolean":
        out["t"] = "b"
    elif t is None and "properties" not in node and "items" not in node:
        pass                                   # any JSON value (DataTransfer data)
    else:
        raise ValueError("unsupported type %r" % (t,))
    return out


# ── typed classes ─────────────────────────────────────────────────────

RESERVED = {"Raw", "Of", "ToJson", "Action", "Version"}


def collect_classes(ctx, msgs):
    """Register one class per message, per object definition, per inline object."""
    for name in sorted(msgs):
        s = msgs[name]
        action = name[:-7] if name.endswith("Request") else name[:-8]
        register(ctx, ctx.prefix + name, s, s.get("description") or s.get("title", ""), action, name)
    for dname in sorted(ctx.defs):
        d = ctx.defs[dname]
        if d.get("type") == "object":
            register(ctx, ctx.prefix + pascal(dname), d, d.get("description", ""), None, None)


def register(ctx, cname, schema, desc, action, msgname):
    if cname in ctx.classes:
        return
    ctx.classes[cname] = (schema, desc, action, msgname)
    ctx.order.append(cname)
    # inline objects (1.6 style): give them a class named after the path
    for pname in sorted(schema.get("properties", {})):
        p = schema["properties"][pname]
        if "$ref" in p:
            continue
        if p.get("type") == "object":
            register(ctx, cname + pascal(pname), p, p.get("description", ""), None, None)
        elif p.get("type") == "array" and "items" in p and "$ref" not in p["items"] \
                and p["items"].get("type") == "object":
            register(ctx, cname + pascal(pname), p["items"], p["items"].get("description", ""), None, None)


def class_of(ctx, owner, pname, node):
    """Class name for an object-typed node reached from owner.pname."""
    if "$ref" in node:
        r = ctx.ref_name(node["$ref"])
        d = ctx.defs[r]
        if d.get("type") == "object":
            return ctx.prefix + pascal(r)
        return None
    if node.get("type") == "object":
        return owner + pascal(pname)
    return None


AM_TYPE = {"string": "string", "int": "int", "float": "float", "bool": "bool"}
GET_FN = {"string": "Str", "int": "Int", "float": "Num", "bool": "Bool"}
PUT_FN = {"string": "PutStr", "int": "PutInt", "float": "PutNum", "bool": "PutBool"}
AT_FN = {"string": "StrAt", "int": "IntAt", "float": "NumAt", "bool": "BoolAt"}
ADD_FN = {"string": "AddStr", "int": "AddInt", "float": "AddNum", "bool": "AddBool"}


def type_note(ctx, node):
    n = resolve(ctx, node)
    bits = []
    if "$ref" in node:
        bits.append(ctx.ref_name(node["$ref"]))
    if "enum" in n:
        e = n["enum"]
        bits.append("one of " + ", ".join(e[:8]) + (", ..." if len(e) > 8 else ""))
    if "maxLength" in n:
        bits.append("max %d chars" % n["maxLength"])
    if n.get("format") == "date-time":
        bits.append("date-time")
    return "; ".join(bits)


def class_deps(ctx, cname):
    """Classes that cname's methods name (the C compiler needs them first)."""
    schema = ctx.classes[cname][0]
    deps = []
    for pname in sorted(schema.get("properties", {})):
        p = schema["properties"][pname]
        node = p
        if resolve(ctx, p).get("type") == "array":
            node = p.get("items", {})
        oc = class_of(ctx, cname, pname, node)
        if oc and oc != cname:
            deps.append(oc)
    return deps


def dependency_order(ctx):
    done, out, active = set(), [], set()

    def visit(c):
        if c in done or c in active:
            return
        active.add(c)
        for d in class_deps(ctx, c):
            visit(d)
        active.discard(c)
        done.add(c)
        out.append(c)
    for c in ctx.order:
        visit(c)
    return out


def emit_class(ctx, cname, out):
    schema, desc, action, msgname = ctx.classes[cname]
    props = schema.get("properties", {})
    req = set(schema.get("required", []))
    used = set(RESERVED)
    lines = []
    w = lines.append
    title = msgname if msgname else cname[len(ctx.prefix):]
    w("// " + title + (" — " + first_sentence(desc) if desc else ""))
    w("public class %s {" % cname)
    w("    public Raw: JsonValue")
    w("")
    w("    public %s() { this.Raw = OcppJson.NewObject() }" % cname)
    w("    public static %s Of(JsonValue j) {" % cname)
    w("        let m = new %s()" % cname)
    w("        if (j != null) { m.Raw = j }")
    w("        return m")
    w("    }")
    if action:
        w('    public static string Action() { return "%s" }' % action)
    w("    public string ToJson() { return Json.Encode(this.Raw) }")

    def unique(n):
        base = n
        while n in used:
            n = n + "_"
        used.add(n)
        return n

    for pname in sorted(props):
        p = props[pname]
        kind = node_kind(ctx, p)
        P = pascal(pname)
        note = type_note(ctx, p)
        w("")
        w("    // %s%s%s" % (pname, " (required)" if pname in req else "", (" — " + note) if note else ""))
        has = unique("Has" + P)
        w('    public bool %s() { return this.Raw.Has("%s") }' % (has, pname))
        if kind in AM_TYPE:
            g = unique(P)
            s = unique("Set" + P)
            w('    public %s %s() { return OcppJson.%s(this.Raw, "%s") }' % (AM_TYPE[kind], g, GET_FN[kind], pname))
            w('    public %s %s(%s v) { OcppJson.%s(this.Raw, "%s", v); return this }'
              % (cname, s, AM_TYPE[kind], PUT_FN[kind], pname))
        elif kind == "any":
            g = unique(P)
            s = unique("Set" + P)
            w('    public JsonValue %s() { return OcppJson.Get(this.Raw, "%s") }' % (g, pname))
            w('    public %s %s(JsonValue v) { OcppJson.Put(this.Raw, "%s", v); return this }' % (cname, s, pname))
        elif kind == "object":
            oc = class_of(ctx, cname, pname, p)
            g = unique(P)
            s = unique("Set" + P)
            w('    public %s %s() { return %s.Of(OcppJson.Obj(this.Raw, "%s")) }' % (oc, g, oc, pname))
            w('    public %s %s(%s v) { OcppJson.Put(this.Raw, "%s", v.Raw); return this }' % (cname, s, oc, pname))
        elif kind == "array":
            items = p.get("items", {})
            if "$ref" not in p and "items" not in p:
                ik = "string"
            else:
                ik = node_kind(ctx, items)
            cnt = unique(P + "Count")
            at = unique(P + "At")
            add = unique("Add" + P)
            w('    public int %s() { return OcppJson.Count(this.Raw, "%s") }' % (cnt, pname))
            if ik in AM_TYPE:
                w('    public %s %s(int i) { return OcppJson.%s(this.Raw, "%s", i) }' % (AM_TYPE[ik], at, AT_FN[ik], pname))
                w('    public %s %s(%s v) { OcppJson.%s(this.Raw, "%s", v); return this }'
                  % (cname, add, AM_TYPE[ik], ADD_FN[ik], pname))
            elif ik == "object":
                oc = class_of(ctx, cname, pname, items)
                w('    public %s %s(int i) { return %s.Of(OcppJson.At(this.Raw, "%s", i)) }' % (oc, at, oc, pname))
                w('    public %s %s(%s v) { OcppJson.Add(this.Raw, "%s", v.Raw); return this }' % (cname, add, oc, pname))
            else:
                raise ValueError("array of arrays in %s.%s" % (cname, pname))
    w("}")
    w("")
    out.extend(lines)


def gen_version(src, vdir, prefix, label):
    msgs = load_version(src, vdir)
    ctx = Ctx(prefix)
    for name in sorted(msgs):
        for dname, d in sorted(msgs[name].get("definitions", {}).items()):
            if dname in ctx.defs:
                a = {k: x for k, x in ctx.defs[dname].items() if k not in ("description", "javaType")}
                b = {k: x for k, x in d.items() if k not in ("description", "javaType")}
                if a != b:
                    raise ValueError("%s: definition %s differs between files" % (label, dname))
                continue
            ctx.defs[dname] = d
    # compact validation table
    table = {
        "v": label,
        "d": {k: compact(ctx, ctx.defs[k]) for k in sorted(ctx.defs)},
        "m": {k: compact(ctx, msgs[k]) for k in sorted(msgs)},
    }
    # typed classes
    collect_classes(ctx, msgs)
    out = [
        "// GENERATED by tools/gen.py from the OCPP %s JSON schemas — do not edit." % label,
        "// Schemas: Open Charge Alliance (see SCHEMAS.md). One class per message and",
        "// per object type; getters read the JSON payload (Raw), setters write it.",
        "",
        "namespace Amalgame.Ev.Ocpp",
        "",
        "import Amalgame.Formats.Json",
        "",
    ]
    for cname in dependency_order(ctx):
        emit_class(ctx, cname, out)
    actions = sorted({n[:-7] for n in msgs if n.endswith("Request")})
    return table, out, ctx.order, actions


def c_string_chunks(text, width=100):
    esc = text.replace("\\", "\\\\").replace('"', '\\"')
    chunks = []
    i = 0
    while i < len(esc):
        j = min(i + width, len(esc))
        while j < len(esc) and esc[j - 1] == "\\":   # never split an escape
            j += 1
        chunks.append('    "' + esc[i:j] + '"')
        i = j
    return chunks


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "schemas-src")
    with open(os.path.join(src, "SOURCE"), encoding="utf-8") as f:
        source = f.read().strip()
    all_classes = []
    hdr = [
        "/* GENERATED by tools/gen.py — do not edit.",
        " * OCPP-J JSON schemas (Open Charge Alliance, see SCHEMAS.md) reduced to the",
        " * keywords the validator checks. Source: " + source,
        " */",
        "#ifndef AMALGAME_EV_OCPP_SCHEMAS_H",
        "#define AMALGAME_EV_OCPP_SCHEMAS_H",
        "",
    ]
    doc = ["# OCPP actions covered", "",
           "Generated by `tools/gen.py` (" + source + "). Every action has typed",
           "request / response classes (`V16`, `V201`, `V21` prefixes) and is",
           "validated on receipt.", ""]
    for vdir, prefix, label in VERSIONS:
        table, am, classes, actions = gen_version(src, vdir, prefix, label)
        all_classes.extend(classes)
        os.makedirs(os.path.join(ROOT, "gen"), exist_ok=True)
        with open(os.path.join(ROOT, "gen", vdir + ".am"), "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(am))
        text = json.dumps(table, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
        hdr.append("static const char amocpp_schema_%s[] =" % vdir)
        hdr.extend(c_string_chunks(text))
        hdr.append(";")
        hdr.append("")
        doc.append("## OCPP %s — %d actions" % (label, len(actions)))
        doc.append("")
        doc.append(", ".join("`%s`" % a for a in actions))
        doc.append("")
    hdr.append("#endif")
    with open(os.path.join(ROOT, "runtime", "Amalgame_Ev_Ocpp_Schemas.h"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(hdr) + "\n")
    os.makedirs(os.path.join(ROOT, "docs"), exist_ok=True)
    with open(os.path.join(ROOT, "docs", "messages.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(doc))
    # class list in amalgame.toml
    path = os.path.join(ROOT, "amalgame.toml")
    with open(path, encoding="utf-8") as f:
        toml = f.read()
    begin = "    # BEGIN GENERATED CLASSES (tools/gen.py)\n"
    end = "    # END GENERATED CLASSES\n"
    a = toml.index(begin) + len(begin)
    b = toml.index(end)
    body = "".join('    "%s",\n' % c for c in all_classes)
    toml = toml[:a] + body + toml[b:]
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(toml)
    print("generated %d classes" % len(all_classes))


if __name__ == "__main__":
    main()
