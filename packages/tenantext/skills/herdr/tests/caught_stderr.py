"""Catch the stderr of a script that a test runs in this process."""
import contextlib
import warnings


@contextlib.contextmanager
def catch_stderr(target):
    """Send stderr to `target`, without the ResourceWarning of another test.

    unittest shows each ResourceWarning. The garbage collector can find an unclosed file of an earlier test at any
    moment, also here, and Python then writes the warning into the caught text. The messages of the script stay."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ResourceWarning)
        with contextlib.redirect_stderr(target):
            yield target
