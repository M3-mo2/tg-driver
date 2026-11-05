"""tgdrive — a generic, reusable Telegram bot driver.

The package drives *any* Telegram bot as a real user over MTProto. It holds no
knowledge of, and no reference to, the bot it drives: the only inputs are a
``@username`` and (optionally) the operator's own user id, both read from a
profile file at runtime.

Public surface:

* :class:`~tgdrive.driver.Driver` — the one place behaviour lives.
* :class:`~tgdrive.core.profile.Profile` — the per-bot profile + policy.
* :func:`~tgdrive.core.paths.state_root` — where runtime state lives.
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__"]
