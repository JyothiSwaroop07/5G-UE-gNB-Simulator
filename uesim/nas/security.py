"""NAS security context: keys, NAS COUNTs, integrity protection (NIA1 / NEA0)."""
import logging

from .. import crypto

log = logging.getLogger("sim")


class SecurityContext:
    def __init__(self):
        self.ksi = 0
        self.kamf = self.knas_int = None
        self.sec_kamf = None   # KAMF whose NAS COUNTs are in use
        self.ul_count = 0
        self.dl_last = -1

    def activate(self, ia):
        """Take the keys into use (Security Mode Command)."""
        self.knas_int = crypto.derive_knas_int(self.kamf, ia)
        # Reset NAS COUNTs only for a new key, not for a retransmitted SMC
        if self.kamf != self.sec_kamf:
            self.ul_count, self.dl_last = 0, -1
            self.sec_kamf = self.kamf

    def protect(self, plain, sht):
        sqn = self.ul_count & 0xFF
        body = bytes([sqn]) + plain
        mac = crypto.nia1(self.knas_int, self.ul_count, 0, body)
        self.ul_count += 1
        return bytes([0x7E, sht]) + mac + body

    def verify_dl(self, buf):
        sqn = buf[6]
        if self.dl_last < 0:
            cnt = sqn
        else:
            cnt = (self.dl_last & ~0xFF) | sqn
            # Only a smaller SQN means the 8-bit counter wrapped. The same
            # SQN again is a retransmission and keeps the same COUNT.
            if sqn < (self.dl_last & 0xFF):
                cnt += 256
        mac = crypto.nia1(self.knas_int, cnt, 1, buf[6:])
        if mac != buf[2:6]:
            # a message that does not verify must not move the COUNT
            log.warning("DL NAS MAC mismatch (count=%d) - check NIA1 / keys", cnt)
        else:
            self.dl_last = max(self.dl_last, cnt)
            log.debug("DL NAS MAC ok (count=%d)", cnt)
