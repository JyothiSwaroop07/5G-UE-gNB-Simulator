"""Milenage, 5G key derivation, NIA1."""
import hashlib
import hmac

from .utils import xor


def aes_ecb(key, block):
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        e = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
        return e.update(block) + e.finalize()
    except ImportError:
        try:
            from Cryptodome.Cipher import AES
        except ImportError:
            from Crypto.Cipher import AES
        return AES.new(key, AES.MODE_ECB).encrypt(block)


def milenage(k, opc, rand, sqn=None, amf=None):
    E = lambda x: aes_ecb(k, x)
    mask = (1 << 128) - 1

    def rot(x, r):
        n = int.from_bytes(x, "big")
        return (((n << r) | (n >> (128 - r))) & mask).to_bytes(16, "big")

    temp = E(xor(rand, opc))
    c = lambda b: bytes(15) + bytes([b])

    def out(r, cc):
        return xor(E(xor(rot(xor(temp, opc), r), cc)), opc)

    o2 = out(0, c(1))
    res, ak = o2[8:], o2[:6]
    ck = out(32, c(2))
    ik = out(64, c(4))
    mac_a = None
    if sqn is not None:
        in1 = sqn + amf + sqn + amf
        o1 = xor(E(xor(temp, xor(rot(xor(in1, opc), 64), bytes(16)))), opc)
        mac_a = o1[:8]
    return res, ck, ik, ak, mac_a


def kdf(key, fc, *params):
    s = bytes([fc])
    for p in params:
        s += p + len(p).to_bytes(2, "big")
    return hmac.new(key, s, hashlib.sha256).digest()


def authenticate(k, opc, rand, autn, snn):
    """5G-AKA UE side: verify AUTN and return (RES*, KSEAF)."""
    # AK first (needs only RAND), then SQN, then MAC-A
    _, ck, ik, ak, _ = milenage(k, opc, rand)
    sqn_xor_ak = autn[:6]
    sqn = xor(sqn_xor_ak, ak)
    res, ck, ik, ak, mac_a = milenage(k, opc, rand, sqn, autn[6:8])
    if mac_a != autn[8:16]:
        raise RuntimeError("AUTN MAC-A mismatch -> wrong K/OPc (or OP vs OPc) in config")
    res_star = kdf(ck + ik, 0x6B, snn, rand, res)[16:]
    kausf = kdf(ck + ik, 0x6A, snn, sqn_xor_ak)
    kseaf = kdf(kausf, 0x6C, snn)
    return res_star, kseaf


def derive_kamf(kseaf, supi, abba):
    return kdf(kseaf, 0x6D, supi, abba)


def derive_knas_int(kamf, ia):
    return kdf(kamf, 0x69, bytes([0x02]), bytes([ia]))[16:]


def nia1(key, count, direction, data):
    # 128-NIA1 == SNOW3G UIA2; NAS bearer = 1 (3GPP access).
    # Different CryptoMobile versions take either FRESH (bearer<<27) or the raw bearer.
    from CryptoMobile.CM import EIA1
    from CryptoMobile.utils import CMException
    try:
        return bytes(EIA1(key, count, 1 << 27, direction, data))
    except CMException:
        return bytes(EIA1(key, count, 1, direction, data))
