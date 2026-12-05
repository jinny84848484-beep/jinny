"""Normalize OpenAI HTTP billing failures without treating them as a balance check."""
import json
import re

BILLING_BLOCK_CODES = frozenset({
    'credit_balance_exhausted', 'insufficient_quota',
    'organization_usage_limit_exceeded', 'organization_spend_limit_exceeded',
    'project_spend_limit_exceeded', 'api_key_spend_limit_exceeded',
    'billing_hard_limit_reached', 'billing_not_active',
})

def billing_block_reason(host, status, payload):
    if host != 'api.openai.com' or status != 429:
        return None
    try:
        e = json.loads(payload).get('error')
    except (AttributeError, TypeError, ValueError):
        return None
    if not isinstance(e, dict):
        return None
    code, kind = e.get('code'), e.get('type')
    if isinstance(code, str) and code in BILLING_BLOCK_CODES:
        return code
    # Older response observed in the Kitchen run. Ignore arbitrary message text,
    # and never override an explicit throttling or other non-billing code.
    message = e.get('message')
    if (code in (None, '', 'insufficient_quota')
            and kind in (None, '', 'insufficient_quota')
            and isinstance(message, str)
            and re.match(r'^You have no credits remaining\.(?:\s|$)', message.strip())):
        return 'credit_balance_exhausted'
    if isinstance(kind, str) and kind in BILLING_BLOCK_CODES:
        return kind
    return None
