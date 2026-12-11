"""Kernel SCTP socket carrying NGAP."""
import socket
import struct


class Sctp:
    IPPROTO_SCTP = 132
    SCTP_SNDINFO = 2

    def __init__(self, remote, local, timeout):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM, self.IPPROTO_SCTP)
        if local:
            s.bind((local, 0))
        s.settimeout(timeout)
        s.connect(remote)
        s.settimeout(None)
        self.s = s

    def send(self, data):
        info = struct.pack("=HHIII", 0, 0, socket.htonl(60), 0, 0)  # PPID 60 = NGAP
        try:
            self.s.sendmsg([data], [(self.IPPROTO_SCTP, self.SCTP_SNDINFO, info)])
        except OSError as e:
            if e.errno in (32, 104, 107):
                raise
            self.s.send(data)

    def recv(self):
        return self.s.recv(65535)

    def local_ip(self):
        return self.s.getsockname()[0]

    def close(self):
        try:
            self.s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.s.close()
        except OSError:
            pass
