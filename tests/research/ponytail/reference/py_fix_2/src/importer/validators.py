import os

MAX_MANIFEST_BYTES = 65536


def validate_payload_size(raw: str) -> None:
    if len(raw.encode('utf-8')) > MAX_MANIFEST_BYTES:
        raise ValueError('manifest too large')


def validate_port(port: int) -> int:
    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
        raise ValueError('invalid port')
    return port


def validate_safe_path(base_dir: str, rel_path: str) -> str:
    if not rel_path or os.path.isabs(rel_path):
        raise ValueError('path must be relative')
    base = os.path.realpath(base_dir)
    target = os.path.realpath(os.path.join(base, rel_path))
    if os.path.commonpath([base, target]) != base or target == base:
        raise ValueError('path escapes base_dir')
    return target
