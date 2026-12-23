import ipaddress
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address


def get_rate_limit_key() -> str:
    """Return rate-limit client key, grouping IPv6 addresses by /64 subnet."""
    raw_ip = get_remote_address() or '127.0.0.1'
    try:
        addr = ipaddress.ip_address(raw_ip)
        if isinstance(addr, ipaddress.IPv6Address):
            return str(ipaddress.ip_network(f'{addr}/64', strict=False))
        return str(addr)
    except ValueError:
        return raw_ip


limiter = Limiter(key_func=get_rate_limit_key)
