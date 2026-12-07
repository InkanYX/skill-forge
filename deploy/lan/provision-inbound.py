"""Create an independent receiver credential without exposing it in output."""
import os
import secrets
from pathlib import Path

path = Path(os.environ['SKILL_FORGE_INBOUND_TOKEN_FILE'])
if path.exists():
    token = path.read_text(encoding='ascii').strip()
    if len(token) < 43:
        raise RuntimeError('Existing receiver token is invalid; refusing to overwrite it.')
else:
    with path.open('x', encoding='ascii') as output:
        output.write(secrets.token_urlsafe(48))
print('Receiver credential is ready; value withheld.')
