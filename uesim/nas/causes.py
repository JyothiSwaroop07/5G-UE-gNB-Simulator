"""Cause names for log and error messages. Not a full table: unknown values print as 'unknown'."""

# 5GMM causes (TS 24.501, 9.11.3.2)
MM = {
    22: "Congestion",
    62: "No network slices available",
    65: "Maximum number of PDU sessions reached",
    67: "Insufficient resources for specific slice and DNN",
    69: "Insufficient resources for specific slice",
    90: "Payload was not forwarded",
    91: "DNN not supported or not subscribed in the slice",
    92: "Insufficient user-plane resources for the PDU session",
}

# 5GSM causes (TS 24.501, 9.11.4.2)
SM = {
    26: "Insufficient resources",
    27: "Missing or unknown DNN",
    28: "Unknown PDU session type",
    29: "User authentication or authorization failed",
    31: "Request rejected, unspecified",
    32: "Service option not supported",
    33: "Requested service option not subscribed",
    38: "Network failure",
    41: "Semantic error in the TFT operation",
    42: "Syntactical error in the TFT operation",
    43: "Invalid PDU session identity",
    44: "Semantic errors in packet filter(s)",
    45: "Syntactical error in packet filter(s)",
    54: "PDU session does not exist",
    59: "Unsupported 5QI value",
    81: "Invalid PTI value",
    83: "Semantic error in the QoS operation",
    84: "Syntactical error in the QoS operation",
    50: "PDU session type IPv4 only allowed",
    51: "PDU session type IPv6 only allowed",
    67: "Insufficient resources for specific slice and DNN",
    68: "Not supported SSC mode",
    69: "Insufficient resources for specific slice",
    70: "Missing or unknown DNN in a slice",
    91: "DNN not supported or not subscribed in the slice",
}


def mm(code):
    return "%d (%s)" % (code, MM.get(code, "unknown"))


def sm(code):
    return "%d (%s)" % (code, SM.get(code, "unknown"))