"""Process-owned lease for hardware mutation; the OS releases it on process exit."""
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


class BoardBusy(RuntimeError):
    pass


class DeviceLease:
    def __init__(self,path=ROOT/'data/device-access.lock'):
        self.path=Path(path)
        self.file=None

    def __enter__(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.file=self.path.open('a+b')
        if self.file.tell()==0:
            self.file.write(b'0');self.file.flush()
        self.file.seek(0)
        try:
            import os
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.file,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as error:
            self.file.close();self.file=None
            raise BoardBusy('The board is reserved for model testing or deployment. Waiting for that work to finish.') from error
        return self

    def __exit__(self,*args):
        if self.file is not None:
            import os
            self.file.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(),msvcrt.LK_UNLCK,1)
            else:
                import fcntl
                fcntl.flock(self.file,fcntl.LOCK_UN)
            self.file.close();self.file=None
