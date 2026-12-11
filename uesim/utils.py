"""Small encoding and parsing helpers."""


def parse_dur(s, default=30.0):
    """'500ms' / '30s' / '2m' / '45' -> seconds."""
    try:
        s = str(s).strip()
        if s.endswith("ms"):
            return float(s[:-2]) / 1000
        if s.endswith("s"):
            return float(s[:-1])
        if s.endswith("m"):
            return float(s[:-1]) * 60
        return float(s)
    except Exception:
        return default


def plmn_bytes(mcc, mnc):
    m = [int(c) for c in mcc]
    n = [int(c) for c in mnc]
    mnc3 = n[2] if len(n) == 3 else 0xF
    return bytes([(m[1] << 4) | m[0], (mnc3 << 4) | m[2], (n[1] << 4) | n[0]])


def bcd(digits):
    d = [int(c) if c != "F" else 0xF for c in digits]
    if len(d) % 2:
        d.append(0xF)
    return bytes((d[i + 1] << 4) | d[i] for i in range(0, len(d), 2))


def xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


def snssai_bytes(sst, sd):
    return bytes([sst]) + (bytes.fromhex(sd) if sd else b"")
