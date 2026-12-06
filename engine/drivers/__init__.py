"""Driver registry — map profile.driver → class"""
from .ratchhour import RatchHourDriver
from .praao import PraaoDriver

_REGISTRY = {
    "ratchhour": RatchHourDriver,
    "praao": PraaoDriver,
}


def get_driver(name: str, profile, logger):
    cls = _REGISTRY.get(name)
    if cls is None:
        avail = ", ".join(_REGISTRY) or "(ไม่มี)"
        raise SystemExit(f"❌ ไม่รู้จัก driver '{name}' — มี: {avail}")
    return cls(profile, logger)
