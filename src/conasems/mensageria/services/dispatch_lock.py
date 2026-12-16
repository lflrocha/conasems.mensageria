
import os
import fcntl

from contextlib import contextmanager

from ..storage import get_db_path
from ..exceptions import MensageriaError


class DispatchLockBusy(MensageriaError):

    pass


@contextmanager
def dispatch_lock():

    db_path = get_db_path()

    db_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    lock_path = db_path.parent / "dispatcher.lock"

    fd = os.open(
        str(lock_path),
        os.O_CREAT | os.O_RDWR,
        0o600
    )

    try:

        try:

            fcntl.flock(
                fd,
                fcntl.LOCK_EX | fcntl.LOCK_NB
            )

        except BlockingIOError as exc:

            raise DispatchLockBusy(
                "Dispatcher ou recuperacao em execucao."
            ) from exc

        yield

    finally:

        os.close(fd)

