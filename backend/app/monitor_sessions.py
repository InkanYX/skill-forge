"""Coordinate dedicated account/site browser storage without exporting cookies."""
import errno
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path


class BrowserSession:
    def __init__(self, handle, profile):
        self.handle = handle
        self.profile = profile
        self.reused = profile is not None and (profile / 'Default').is_dir()
        self.metadata_file = profile / '.skill-forge-session.json' if profile is not None else None
        self.verified_at = None

    def public_info(self):
        if self.profile is None:
            return {'mode': 'incognito', 'storage_reused': False,
                'last_human_verification_at': self.verified_at, 'scope': 'task',
                'note': '本任务使用无痕会话，结束后不保留 Cookie 或站点存储。'}
        try:
            value = json.loads(self.metadata_file.read_text(encoding='utf-8'))
            stamp = value.get('last_human_verification_at')
            if not isinstance(stamp, str) or len(stamp) > 40:
                stamp = None
        except (OSError, ValueError, AttributeError):
            stamp = None
        return {'mode': 'persistent', 'storage_reused': self.reused, 'last_human_verification_at': stamp,
            'scope': 'account-platform', 'note': '沿用专用浏览器会话；验证是否仍有效由网站决定。'}

    def mark_verified(self):
        """Record only a completed human verification, never credentials."""
        if self.profile is None:
            self.verified_at = datetime.now(timezone.utc).isoformat()
            return True
        try:
            self.profile.mkdir(parents=True, exist_ok=True)
            temporary = self.metadata_file.with_suffix('.tmp')
            temporary.write_text(json.dumps({'last_human_verification_at': datetime.now(timezone.utc).isoformat()}), encoding='utf-8')
            temporary.replace(self.metadata_file)
        except OSError:
            # The optional display timestamp must not invalidate a successful
            # human action. The browser owns persistence of actual site storage.
            return False
        return True

    def release(self):
        if self.handle is None:
            return
        handle, self.handle = self.handle, None
        try:
            if os.name == 'nt':
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def acquire_browser_session(directory, owner, platform):
    """Nonblocking; None means queued work should wait without a new attempt.

    Both workers share this lock and profile. Legacy discovery storage is reused
    in place only if no established monitoring profile exists; never merge cookies.
    """
    if platform not in ('amazon', 'walmart'):
        raise ValueError('Unsupported monitoring platform.')
    directory = Path(directory).resolve()
    owner_key = hashlib.sha256(str(owner).encode('utf-8')).hexdigest()
    locks = directory / 'monitor-session-locks'
    locks.mkdir(parents=True, exist_ok=True)
    handle = (locks / f'{owner_key}-{platform}.lock').open('a+b')
    try:
        # Windows byte range locks can extend beyond EOF, so an empty lock file
        # is sufficient. Never truncate/unlink a lock file while another owns it.
        if os.name == 'nt':
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        handle.close()
        if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return None
        raise
    try:
        profile = directory / 'monitor-browser-sessions' / owner_key / platform
        if platform == 'walmart' and not (profile / 'Default').is_dir():
            legacy = directory / 'monitor-discovery-sessions' / owner_key
            if (legacy / 'Default').is_dir():
                profile = legacy
        if not profile.resolve().is_relative_to(directory):
            raise ValueError('Browser session must stay inside its data environment.')
        return BrowserSession(handle, profile)
    except BaseException:
        # Closing a descriptor also releases its OS lock after a failed setup.
        handle.close()
        raise
