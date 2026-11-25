"""Auditable API cost estimates; measured tokens are distinct from billing."""
import os
from urllib.parse import urlsplit

DEEPSEEK_PRICING_SOURCE='https://api-docs.deepseek.com/quick_start/pricing/'


def estimate_usage(usage,model,endpoint):
    rates=(os.getenv('LLM_INPUT_USD_PER_MILLION'),os.getenv('LLM_OUTPUT_USD_PER_MILLION'))
    if not usage:return dict(estimated_usd=None,cost_basis='usage_unavailable')
    prompt=usage.get('prompt_tokens',0);output=usage.get('completion_tokens',0)
    if all(rates):
        value=(prompt*float(rates[0])+output*float(rates[1]))/1e6
        return dict(estimated_usd=value,cost_basis='configured_rates_estimate_not_invoice',currency='USD')
    if urlsplit(endpoint).hostname=='api.deepseek.com' and model=='deepseek-flash':
        hit=usage.get('prompt_cache_hit_tokens');miss=usage.get('prompt_cache_miss_tokens')
        split=hit is not None and miss is not None and hit+miss==prompt
        low=((hit*.003+miss*.15) if split else prompt*.003)+output*.6
        high=((hit*.006+miss*.3) if split else prompt*.3)+output*1.2
        return dict(estimated_usd=high/1e6,estimated_usd_low=low/1e6,estimated_usd_high=high/1e6,
            currency='USD',cost_basis='published_rate_upper_bound_not_invoice',pricing_source=DEEPSEEK_PRICING_SOURCE,
            pricing_verified_date='2026-11-25',cache_split_known=split,
            pricing_note='Flash USD per 1M: cache hit 0.003–0.006, miss 0.15–0.30, output 0.60–1.20. '
                'Range covers peak/off-peak and unknown holiday tier; account discounts and invoice are not known.')
    return dict(estimated_usd=None,cost_basis='rates_not_configured')
