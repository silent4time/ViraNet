"""OpenVPN profile helpers shared by the shop and the official-client profile builder."""
import re

_REMOTE_RE = re.compile(r"^\s*remote\s+(\S+)(?:\s+(\S+))?(?:\s+(\S+))?\s*$")
_PROTO_RE = re.compile(r"^\s*proto\s+(\S+)\s*$")
_TIMEOUT_RE = re.compile(r"^\s*(connect-timeout|server-poll-timeout)\s+\S+\s*$")
PER_REMOTE_TIMEOUT = 15

def _ovpn_parts(text):
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    proto = None
    for l in lines:
        m = _PROTO_RE.match(l)
        if m:
            proto = m.group(1)
    remotes, rest, first = [], [], -1
    for l in lines:
        m = _REMOTE_RE.match(l)
        if m:
            if first < 0:
                first = len(rest)
            parts = ["remote", m.group(1), m.group(2) or "1194", m.group(3) or proto or ""]
            remotes.append(" ".join(p for p in parts if p))
            continue
        if _PROTO_RE.match(l) or _TIMEOUT_RE.match(l):
            continue
        rest.append(l.rstrip())
    if not remotes:
        return None
    return remotes, rest, max(first, 0)

def merge_ovpn(texts):
    """Fold profiles of one server that differ only in remote/proto (e.g. s7 TCP 70 + UDP 71) into one
    profile with every remote, so OpenVPN tries each transport. None when keys/settings differ.
    Mirrors ir.viranet.OvpnMerge in the app."""
    texts = [t for t in texts if t and t.strip()]
    if not texts:
        return None
    if len(texts) == 1:
        return texts[0]
    parsed = [_ovpn_parts(t) for t in texts]
    if any(p is None for p in parsed):
        return None
    body = lambda p: [l for l in p[1] if l.strip() and not l.lstrip().startswith(("#", ";"))]
    if any(body(p) != body(parsed[0]) for p in parsed):
        return None
    remotes = []
    for p in parsed:
        for r in p[0]:
            if r not in remotes:
                remotes.append(r)
    if len(remotes) == 1:
        return texts[0]
    _, rest, first = parsed[0]
    return "\n".join(rest[:first] + remotes + [f"connect-timeout {PER_REMOTE_TIMEOUT}"] + rest[first:])

