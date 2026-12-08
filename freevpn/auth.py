"""Telegram Mini App HMAC verification; identity never comes from client IDs."""
import hashlib
import hmac
import json
import re
import time
from urllib.parse import parse_qsl

from .errors import VPNError


def validate_init_data(raw, bot_token, now=None, max_age=86400):
    now = time.time() if now is None else now
    if not isinstance(raw, str) or not raw or len(raw) > 16384:
        raise VPNError('authentication_required', 401)
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True, max_num_fields=32)
        fields = dict(pairs)
        if len(pairs) != len(fields) or not re.fullmatch('[a-fA-F0-9]{64}', fields.get('hash', '')):
            raise ValueError()
        supplied = fields.pop('hash')
        check = '\n'.join(f'{key}={value}' for key, value in sorted(fields.items()))
        secret = hmac.new(b'WebAppData', bot_token.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(supplied.lower(), expected):
            raise ValueError()
        issued = int(fields['auth_date'])
        user = json.loads(fields['user'])
        if (issued > now + 60 or now - issued > max_age or not isinstance(user, dict)
                or type(user.get('id')) is not int or not 0 < user['id'] < 2**52
                or user.get('is_bot')):
            raise ValueError()
    except (ValueError, KeyError, TypeError, OverflowError):
        raise VPNError('authentication_required', 401) from None
    return {key: user[key] for key in ('id', 'first_name', 'last_name', 'username', 'language_code') if key in user}
