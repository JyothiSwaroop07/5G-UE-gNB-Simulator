from ...nas import constants as c
from . import mobility

def periodic(ue, tac=None):
    mobility.run(ue, ue.gnb, tac, c.REGISTRATION_PERIODIC)

def with_guti(ue, tac=None):
    mobility.run(ue, ue.gnb, tac, c.REGISTRATION_INITIAL)