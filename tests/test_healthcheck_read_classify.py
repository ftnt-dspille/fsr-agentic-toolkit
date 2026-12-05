from fsr_agentic_toolkit.verbs.tools import _NETWORK_FAILURE


def test_network_failures_mean_unreachable():
    for msg in ["NameResolutionError: Failed to resolve 'x.invalid'", "Connection refused", "Read timed out",
                "Max retries exceeded", "502 Bad Gateway", "SSL: CERTIFICATE_VERIFY_FAILED"]:
        assert _NETWORK_FAILURE.search(msg), msg


def test_operation_bugs_are_not_unreachable():
    for msg in ["'NoneType' object is not iterable", "KeyError: 'data'", "Invalid credentials"]:
        assert not _NETWORK_FAILURE.search(msg), msg
