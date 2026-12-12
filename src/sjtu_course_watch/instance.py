"""One writer per runtime. OS file locks are released on process exit."""
from contextlib import contextmanager
import errno
import hashlib
import os
from pathlib import Path


def channel_name(runtime):
    canonical = os.path.normcase(str(Path(runtime).resolve()))
    return "sjtu-" + hashlib.sha256(os.fsencode(canonical)).hexdigest()[:20]


@contextmanager
def own_runtime(runtime):
    runtime = Path(runtime)
    runtime.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Never unlink a lock file while another process may still hold its inode.
    fd = os.open(runtime / "instance.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            yield False
        else:
            yield True
    finally:
        os.close(fd)
